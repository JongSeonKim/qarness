from fastapi import APIRouter, Response

from backend.app.console.api.responses import account_errors
from backend.app.console.schema import ChangeOwnPassword, ChangeTemporaryPassword, CurrentUser, Login, LoginResult
from backend.app.console.service import account_sessions, accounts
from backend.app.user.security import (
    COOKIE_NAME,
    ClientIP,
    CurrentActor,
    CurrentCredentials,
    RequestId,
    RequireOrigin,
    install_cookie,
)
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.post('/login', dependencies=[RequireOrigin], responses=account_errors(401, 403, 409, 422, 429, 503))
async def login_console(
    response: Response, body: Login, sessions: CurrentSessionFactory, ip: ClientIP, event_id: RequestId
) -> LoginResult:
    result = await account_sessions.login_console(body, sessions, ip, event_id)
    install_cookie(response, result.session)
    return result.result


@router.get('/me', responses=account_errors(401, 403, 409, 503))
async def read_console_identity(actor: CurrentActor, db: CurrentReadSession) -> CurrentUser:
    return await accounts.current_user(db, actor)


@router.delete('/session', status_code=204, dependencies=[RequireOrigin], responses=account_errors(403, 409, 503))
async def logout_console(response: Response, credentials: CurrentCredentials, sessions: CurrentSessionFactory) -> None:
    await account_sessions.logout_console(credentials, sessions)
    response.delete_cookie(COOKIE_NAME, secure=True, httponly=True, samesite='strict')


@router.put(
    '/me/password',
    status_code=204,
    dependencies=[RequireOrigin],
    responses=account_errors(401, 403, 409, 422, 429, 503),
)
async def change_console_password(
    response: Response,
    credentials: CurrentCredentials,
    body: ChangeOwnPassword | ChangeTemporaryPassword,
    sessions: CurrentSessionFactory,
    ip: ClientIP,
    event_id: RequestId,
) -> None:
    install_cookie(response, await account_sessions.change_password(credentials, body, sessions, ip, event_id))
