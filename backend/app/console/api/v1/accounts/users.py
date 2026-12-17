from typing import Annotated
from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import console_errors
from backend.app.console.schema import CreateUser, ReissuePassword, TemporaryPassword, User
from backend.app.console.service import user_management
from backend.app.user.security import AuthorizedWrite, RequireOrigin, UserManager, UserManagerWriter
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
NewUser = Annotated[AuthorizedWrite[CreateUser], UserManagerWriter(CreateUser)]
Reissue = Annotated[AuthorizedWrite[ReissuePassword], UserManagerWriter(ReissuePassword, 'user_id')]


@router.get('/users', responses=console_errors(401, 403, 409, 503))
async def list_console_users(_actor: UserManager, db: CurrentReadSession) -> list[User]:
    return await user_management.list_users(db)


@router.post(
    '/users',
    status_code=201,
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def create_console_user(
    command: NewUser, sessions: CurrentSessionFactory, event_id: RequestId
) -> TemporaryPassword:
    return await user_management.create_user(command.actor.identity, command.body, sessions, event_id)


@router.post(
    '/users/{user_id}/temporary-password',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def reissue_console_password(
    command: Reissue,
    user_id: UUID,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> TemporaryPassword:
    return await user_management.reissue_password(command.actor.identity, user_id, command.body, sessions, event_id)
