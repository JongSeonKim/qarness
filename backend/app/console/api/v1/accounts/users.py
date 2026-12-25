from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from backend.app.console.api.responses import console_errors
from backend.app.console.schema import CreateUser, ReissuePassword, TemporaryPassword, User
from backend.app.console.service import user_access, user_management
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/users', responses=console_errors(401, 403, 409, 503))
async def list_console_users(
    actor: Annotated[Principal, Depends(requires_read('console.user.manage', admin=True))], db: CurrentReadSession
) -> list[User]:
    return await user_management.list_users(db)


@router.post(
    '/users',
    status_code=201,
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def create_console_user(
    actor: Annotated[Principal, Depends(requires('console.user.manage', admin=True))],
    body: CreateUser,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> TemporaryPassword:
    return await user_management.create_user(actor.identity, body, sessions, event_id)


@router.post(
    '/users/{user_id}/temporary-password',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def reissue_console_password(
    actor: Annotated[Principal, Depends(requires('console.user.manage', admin=True))],
    user_id: UUID,
    body: ReissuePassword,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> TemporaryPassword:
    return await user_management.reissue_password(actor.identity, user_id, body, sessions, event_id)


@router.post(
    '/users/{user_id}/disable',
    status_code=204,
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def disable_console_user(
    actor: Annotated[Principal, Depends(requires('console.user.manage', admin=True))],
    request: Request,
    user_id: UUID,
    body: ReissuePassword,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> None:
    await user_access.disable_user(
        actor.identity,
        sessions,
        user_id,
        body,
        event_id,
        review_dispatch_enabled=request.app.state.review_dispatch_enabled,
        wake=request.app.state.control_connections.wake,
    )


@router.post(
    '/users/{user_id}/reactivate',
    dependencies=[RequireOrigin],
    responses=console_errors(401, 403, 404, 409, 422, 503),
)
async def reactivate_console_user(
    actor: Annotated[Principal, Depends(requires('console.user.manage', admin=True))],
    user_id: UUID,
    body: ReissuePassword,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> TemporaryPassword:
    return await user_management.reactivate_user(actor.identity, user_id, body, sessions, event_id)
