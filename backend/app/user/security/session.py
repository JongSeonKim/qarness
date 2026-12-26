from typing import TYPE_CHECKING, Annotated
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from fastapi import Depends, Request

from backend.app.user.service import sessions
from backend.app.user.service.sessions import Principal as Principal
from backend.app.user.service.sessions import SessionIdentity
from backend.common.exception.contract_failure import ContractFailureError
from backend.common.http import COOKIE_NAME
from backend.core.conf import settings
from backend.core.origin import normalized_origin
from backend.database.db import CurrentReadSession, CurrentSessionFactory, open_request_session

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

_USER_HEADER = 'X-QA-User'
_READ_METHODS = ('GET', 'HEAD')


def _require_origin(request: Request) -> None:
    allowed = settings.PUBLIC_ORIGIN or f'http://{settings.WEB_HOST}:59010'
    values = request.headers.getlist('origin')
    if len(values) != 1 or normalized_origin(values[0]) != allowed:
        raise ContractFailureError('ORIGIN_MISMATCH')


def _require_tab_user(request: Request, account_id: UUID) -> None:
    if request.headers.getlist(_USER_HEADER) != [str(account_id)]:
        raise ContractFailureError('FORBIDDEN')


def _refuse_other_tab_user(request: Request, account_id: UUID) -> None:
    # Evidence links and EventSource cannot set the tab header, so only reject an explicit mismatch.
    values = request.headers.getlist(_USER_HEADER)
    if values and values != [str(account_id)]:
        raise ContractFailureError('SESSION_EXPIRED')


RequireOrigin = Depends(_require_origin)


def _tab_user_check(request: Request) -> Callable[[Principal], None]:
    # Some reads authenticate inside their own transaction and can check the tab only after that.

    def check(actor: Principal) -> None:
        _refuse_other_tab_user(request, actor.account.id)

    return check


TabUserCheck = Annotated['Callable[[Principal], None]', Depends(_tab_user_check)]


def requires(
    *permissions: str, admin: bool = False, restricted_ok: bool = False
) -> Callable[[Request, SessionFactory], Awaitable[Principal]]:
    # Keep this dependency first and free of validated inputs so FastAPI cannot skip authorization on invalid input.
    # The session closes before external I/O, so writes must recheck permissions in their transaction.

    async def authorized_actor(request: Request, factory: CurrentSessionFactory) -> Principal:
        async with open_request_session(factory) as db:
            actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME), restricted_ok=restricted_ok)
            if request.method in _READ_METHODS:
                _refuse_other_tab_user(request, actor.account.id)
            else:
                _require_tab_user(request, actor.account.id)
            if permissions or admin:
                await sessions.require_permission(db, actor, *permissions, admin=admin)
        return actor

    return authorized_actor


def requires_read(*permissions: str, admin: bool = False) -> Callable[[Request, AsyncSession], Awaitable[Principal]]:
    # Authorize against the same snapshot as the response so a concurrent permission change cannot split the read.

    async def authorized_reader(request: Request, db: CurrentReadSession) -> Principal:
        actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME))
        # The reserved console URLs also pass writes through this dependency.
        if request.method in _READ_METHODS:
            _refuse_other_tab_user(request, actor.account.id)
        if permissions or admin:
            await sessions.require_permission(db, actor, *permissions, admin=admin, read_snapshot=True)
        return actor

    return authorized_reader


CurrentActor = Annotated[Principal, Depends(requires_read())]


def require_human_credential(request: Request) -> None:
    if not request.cookies.get(COOKIE_NAME) and request.headers.get('authorization'):
        raise ContractFailureError('FORBIDDEN')


def require_account_owner(request: Request) -> None:
    if not request.cookies.get(COOKIE_NAME) and request.headers.get('authorization'):
        raise ContractFailureError('WRONG_OWNER')


async def _logout_actor(request: Request, db: CurrentReadSession) -> SessionIdentity | None:
    try:
        actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME), restricted_ok=True)
    except ContractFailureError as exc:
        if exc.status != 401:
            raise
        return None
    if not actor.restricted:
        _require_tab_user(request, actor.account.id)
    return actor.identity


LogoutActor = Annotated[SessionIdentity | None, Depends(_logout_actor)]
