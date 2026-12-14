"""관리자가 만든 초대와 세션 없이 사용하는 S2 가입."""

from typing import TYPE_CHECKING, Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import true
from starlette.concurrency import run_in_threadpool

from backend.app.catalog.service import projects
from backend.app.console.api.validation import ConsoleRoute, errors
from backend.app.console.schema.invites import (
    InviteAccept,
    InviteCreate,
    InviteCreated,
    InviteInspection,
    InviteToken,
    InviteView,
)
from backend.app.system.service import audit_service
from backend.app.user.domain.credentials import hash_password
from backend.app.user.domain.rbac import PermissionCode
from backend.app.user.security.session import CurrentUser, require_origin
from backend.app.user.service import invites, project_access
from backend.common.authorization import require_permission, require_project_found
from backend.common.errors import error_response
from backend.database.db import Database

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from backend.common.rate_limit import RateLimit


class InviteSignupRoute(ConsoleRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            require_origin(request)
            limiters: dict[str, RateLimit] = request.app.state.invite_rate_limits
            limiter = limiters[self.name]
            retry_after = limiter.admit(request.client.host if request.client else '')
            if retry_after is not None:
                response = error_response(429, 'RATE_LIMITED', '잠시 뒤 다시 시도하세요.', retryable=True)
                response.headers['Retry-After'] = str(retry_after)
                return response
            return await handler(request)

        return guarded


router = APIRouter(prefix='/api/v1/console/invites', tags=['콘솔 초대'], route_class=ConsoleRoute)
signup_router = APIRouter(prefix='/api/v1/console/invites', tags=['콘솔 초대'], route_class=InviteSignupRoute)


@router.get('', responses=errors(401, 403, 409))
async def list_invites(request: Request, actor: CurrentUser) -> list[InviteView]:
    require_permission(actor, PermissionCode.user_manage)
    db: Database = request.app.state.db
    async with db.sessions() as session:
        return [InviteView.model_validate(invite) for invite in await invites.list_invites(session)]


@router.post('', status_code=201, responses=errors(401, 403, 404, 409, 422))
async def create_invite(request: Request, actor: CurrentUser, data: InviteCreate) -> InviteCreated:
    require_permission(actor, PermissionCode.user_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        scope = project_access.visible_projects(actor, projects.project_id_column())
        active = await projects.lock_active_project_ids(session, data.project_ids, scope)
        require_project_found(active if active == data.project_ids else None)
        invite, token = await invites.create(session, data.email, data.expires_in_days, active)
        await audit_service.record(
            session, 'invite.created', actor_id=actor.account_id, details={'inviteId': str(invite.id)}
        )
        return InviteCreated(
            id=invite.id,
            email=invite.email,
            expires_at=invite.expires_at,
            state=invite.state,
            token=token,
            link=f'/invite#t={token}',
        )


@router.post('/{invite_id}/cancel', status_code=204, response_class=Response, responses=errors(401, 403, 404, 409, 422))
async def cancel_invite(request: Request, actor: CurrentUser, invite_id: UUID) -> Response:
    require_permission(actor, PermissionCode.user_manage)
    db: Database = request.app.state.db
    async with db.sessions.begin() as session:
        await invites.cancel(session, invite_id)
        await audit_service.record(
            session, 'invite.cancelled', actor_id=actor.account_id, details={'inviteId': str(invite_id)}
        )
    return Response(status_code=204)


@signup_router.post('/inspect', response_model_exclude_none=True, responses=errors(403, 404, 409, 422, 429))
async def inspect_invite(request: Request, data: InviteToken) -> InviteInspection:
    db: Database = request.app.state.db
    async with db.sessions() as session:
        state, email = await invites.inspect(session, data.token.get_secret_value())
    return InviteInspection(state=state, email=email)


@signup_router.post('/accept', status_code=201, response_class=Response, responses=errors(403, 404, 409, 422, 429))
async def accept_invite(request: Request, data: InviteAccept) -> Response:
    db: Database = request.app.state.db
    password_hash = await run_in_threadpool(hash_password, data.password.get_secret_value())
    async with db.sessions.begin() as session:
        invite = await invites.by_token(session, data.token.get_secret_value(), lock=True)
        invited_ids = await invites.project_ids(session, invite.id)
        active_ids = await projects.lock_active_project_ids(session, invited_ids, true())
        account_id = await invites.accept(session, invite, password_hash)
        await project_access.grant_projects(session, account_id, active_ids)
        await audit_service.record(
            session, 'invite.accepted', actor_id=account_id, subject_id=account_id, details={'inviteId': str(invite.id)}
        )
    return Response(status_code=201)
