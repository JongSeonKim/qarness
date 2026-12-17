from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import account_errors
from backend.app.console.schema import CreateUser, ReissuePassword, TemporaryPassword, User
from backend.app.console.service import user_management
from backend.app.user.security import CurrentCredentials, RequestId, RequireOrigin, UserManager
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/users', responses=account_errors(401, 403, 409, 503))
async def list_console_users(_actor: UserManager, db: CurrentReadSession) -> list[User]:
    return await user_management.list_users(db)


@router.post(
    '/users',
    status_code=201,
    dependencies=[RequireOrigin],
    responses=account_errors(401, 403, 404, 409, 422, 503),
)
async def create_console_user(
    credentials: CurrentCredentials, body: CreateUser, sessions: CurrentSessionFactory, event_id: RequestId
) -> TemporaryPassword:
    return await user_management.create_user(credentials, body, sessions, event_id)


@router.post(
    '/users/{user_id}/temporary-password',
    dependencies=[RequireOrigin],
    responses=account_errors(401, 403, 404, 409, 422, 503),
)
async def reissue_console_password(
    credentials: CurrentCredentials,
    user_id: UUID,
    body: ReissuePassword,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> TemporaryPassword:
    return await user_management.reissue_password(credentials, user_id, body, sessions, event_id)
