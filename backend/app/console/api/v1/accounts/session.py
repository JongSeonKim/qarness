from typing import Annotated

from fastapi import APIRouter, Response

from backend.app.console.api.responses import console_errors
from backend.app.console.schema import ChangeOwnPassword, ChangeTemporaryPassword, CurrentUser, Login, LoginResult
from backend.app.console.service import account_sessions
from backend.app.user.security import AuthorizedWrite, CurrentActor, LogoutActor, PasswordWriter, RequireOrigin
from backend.common.http import COOKIE_NAME, ClientIP, RequestId, install_cookie
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
PasswordChange = ChangeOwnPassword | ChangeTemporaryPassword
PasswordCommand = Annotated[AuthorizedWrite[PasswordChange], PasswordWriter(PasswordChange)]


@router.post('/login', dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 422, 429, 503))
async def login_console(
    response: Response, body: Login, sessions: CurrentSessionFactory, ip: ClientIP, event_id: RequestId
) -> LoginResult:
    result = await account_sessions.login_console(body, sessions, ip, event_id)
    install_cookie(response, token=result.session.token, max_age=result.session.max_age)
    return result.result


@router.get('/me', responses=console_errors(401, 403, 409, 503))
async def read_console_identity(actor: CurrentActor, db: CurrentReadSession) -> CurrentUser:
    return await account_sessions.current_user(db, actor)


@router.delete('/session', status_code=204, dependencies=[RequireOrigin], responses=console_errors(403, 409, 503))
async def logout_console(response: Response, actor: LogoutActor, sessions: CurrentSessionFactory) -> None:
    await account_sessions.logout_console(actor, sessions)
    response.delete_cookie(COOKIE_NAME, secure=True, httponly=True, samesite='strict')


@router.put(
    '/me/password',
    status_code=204,
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 409, 422, 429, 503),
)
async def change_console_password(
    response: Response,
    command: PasswordCommand,
    sessions: CurrentSessionFactory,
    ip: ClientIP,
    event_id: RequestId,
) -> None:
    session = await account_sessions.change_password(command.actor, command.body, sessions, ip, event_id)
    install_cookie(response, token=session.token, max_age=session.max_age)
