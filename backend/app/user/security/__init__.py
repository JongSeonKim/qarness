from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated
from uuid import UUID, uuid4

from fastapi import Depends, Request

from backend.app.user.service.sessions import Principal, effective_permissions, find_principal, now_utc
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings
from backend.core.origin import normalized_origin
from backend.database.db import CurrentReadSession  # ruff:ignore[typing-only-first-party-import]
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi import Response

    from backend.app.user.service.sessions import IssuedSession
    from backend.database import AsyncSession

COOKIE_NAME = '__Host-qarness-web-session'
USER_HEADER = 'X-QA-User'


def require_origin(request: Request) -> None:
    allowed = settings.PUBLIC_ORIGIN or f'http://{settings.WEB_HOST}:59010'
    values = request.headers.getlist('origin')
    if len(values) != 1 or normalized_origin(values[0]) != allowed:
        raise ContractFailureError('ORIGIN_MISMATCH')


@dataclass(frozen=True, slots=True)
class SessionCredentials:
    token: str | None = field(repr=False)
    tab_users: tuple[str, ...]


def read_credentials(request: Request) -> SessionCredentials:
    return SessionCredentials(request.cookies.get(COOKIE_NAME), tuple(request.headers.getlist(USER_HEADER)))


def require_tab_user(credentials: SessionCredentials, account_id: UUID) -> None:
    if credentials.tab_users != (str(account_id),):
        raise ContractFailureError('FORBIDDEN')


def request_id() -> UUID:
    value = get_request_trace_id()
    return UUID(value) if value else uuid4()


def client_ip(request: Request) -> str:
    # Uvicorn applies proxy headers only for its configured trusted peers.
    return request.client.host if request.client else 'unknown'


def install_cookie(response: Response, session: IssuedSession) -> None:
    response.set_cookie(
        COOKIE_NAME, session.token, secure=True, httponly=True, samesite='strict', max_age=session.max_age
    )


async def principal_for(
    credentials: SessionCredentials, db: AsyncSession, *, restricted_ok: bool = False, lock: bool = False
) -> Principal:
    token = credentials.token
    if not token or len(token) > 4096:
        raise ContractFailureError('SESSION_EXPIRED')
    principal = await find_principal(db, token, lock=lock)
    if principal is None:
        raise ContractFailureError('SESSION_EXPIRED')
    now = now_utc()
    temporary_expiry = principal.account.temporary_password_expires_at
    if restricted_ok and temporary_expiry is not None and now >= temporary_expiry:
        raise ContractFailureError('TEMPORARY_PASSWORD_EXPIRED')
    if now >= principal.session.expires_at:
        raise ContractFailureError('SESSION_EXPIRED')
    if principal.restricted and not restricted_ok:
        raise ContractFailureError('PASSWORD_CHANGE_REQUIRED')
    return principal


async def require_permission(db: AsyncSession, actor: Principal, code: str, *, admin: bool = False) -> None:
    if (admin and actor.role != 'admin') or code not in await effective_permissions(db, actor):
        raise ContractFailureError('FORBIDDEN')


CurrentCredentials = Annotated[SessionCredentials, Depends(read_credentials)]
RequestId = Annotated[UUID, Depends(request_id)]
ClientIP = Annotated[str, Depends(client_ip)]
RequireOrigin = Depends(require_origin)


async def current_actor(credentials: CurrentCredentials, db: CurrentReadSession) -> Principal:
    return await principal_for(credentials, db)


CurrentActor = Annotated[Principal, Depends(current_actor)]


def _permitted(code: str, *, admin: bool = False) -> Callable[[Principal, AsyncSession], Awaitable[Principal]]:
    async def actor_for_permission(actor: CurrentActor, db: CurrentReadSession) -> Principal:
        await require_permission(db, actor, code, admin=admin)
        return actor

    return actor_for_permission


QAReader = Annotated[Principal, Depends(_permitted('console.qa.read'))]
ProjectManager = Annotated[Principal, Depends(_permitted('console.project.manage', admin=True))]
UserManager = Annotated[Principal, Depends(_permitted('console.user.manage', admin=True))]
SystemReader = Annotated[Principal, Depends(_permitted('console.system.read', admin=True))]
