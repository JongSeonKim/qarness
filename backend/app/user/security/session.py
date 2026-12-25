from dataclasses import dataclass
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


def _require_origin(request: Request) -> None:
    allowed = settings.PUBLIC_ORIGIN or f'http://{settings.WEB_HOST}:59010'
    values = request.headers.getlist('origin')
    if len(values) != 1 or normalized_origin(values[0]) != allowed:
        raise ContractFailureError('ORIGIN_MISMATCH')


def _require_tab_user(request: Request, account_id: UUID) -> None:
    if request.headers.getlist(_USER_HEADER) != [str(account_id)]:
        raise ContractFailureError('FORBIDDEN')


def _refuse_other_tab_user(request: Request, account_id: UUID) -> None:
    """End a read from a tab that shows another account. Evidence links and EventSource send no header."""
    values = request.headers.getlist(_USER_HEADER)
    if values and values != [str(account_id)]:
        raise ContractFailureError('SESSION_EXPIRED')


RequireOrigin = Depends(_require_origin)


def _tab_user_check(request: Request) -> Callable[[Principal], None]:
    """Defer the tab check of a read that authenticates inside its own transaction."""

    def check(actor: Principal) -> None:
        _refuse_other_tab_user(request, actor.account.id)

    return check


TabUserCheck = Annotated['Callable[[Principal], None]', Depends(_tab_user_check)]


async def _current_actor(request: Request, db: CurrentReadSession) -> Principal:
    """Authenticate a console read. Every full-session read passes here before permission and target checks."""
    actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME))
    # The reserved console URLs also pass writes through this dependency.
    if request.method in ('GET', 'HEAD'):
        _refuse_other_tab_user(request, actor.account.id)
    return actor


CurrentActor = Annotated[Principal, Depends(_current_actor)]


async def _read_actor(request: Request, db_sessions: CurrentSessionFactory) -> Principal:
    """Authenticate a console read whose handler releases the database before external I/O."""
    async with open_request_session(db_sessions) as db:
        actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME))
    if request.method in ('GET', 'HEAD'):
        _refuse_other_tab_user(request, actor.account.id)
    return actor


ReadActor = Annotated[Principal, Depends(_read_actor)]


def _permitted(code: str, *, admin: bool = False) -> Callable[[Principal, AsyncSession], Awaitable[Principal]]:
    async def actor_for_permission(actor: CurrentActor, db: CurrentReadSession) -> Principal:
        await sessions.require_permission(db, actor, code, admin=admin)
        return actor

    return actor_for_permission


_qa_reader = _permitted('console.qa.read')
QAReader = Annotated[Principal, Depends(_qa_reader)]
ProjectManager = Annotated[Principal, Depends(_permitted('console.project.manage', admin=True))]
UserManager = Annotated[Principal, Depends(_permitted('console.user.manage', admin=True))]
SystemReader = Annotated[Principal, Depends(_permitted('console.system.read', admin=True))]


async def authorize_qa_read(request: Request, db: CurrentReadSession) -> Principal:
    actor = await _current_actor(request, db)
    return await _qa_reader(actor, db)


async def authorize_project_read(request: Request, db: CurrentReadSession, project_id: UUID) -> Principal:
    actor = await authorize_qa_read(request, db)
    await sessions.authorized_project_scope(db, actor, project_id)
    return actor


async def _read_project_with_item_id(
    request: Request, db: CurrentReadSession, project_id: UUID, item_id: UUID
) -> Principal:
    # FastAPI validates both path IDs before running the shared authorization.
    return await authorize_project_read(request, db, project_id)


ProjectReader = Annotated[Principal, Depends(authorize_project_read)]
ProjectItemReader = Annotated[Principal, Depends(_read_project_with_item_id)]


@dataclass(frozen=True, slots=True)
class AuthorizedWrite[Body]:
    actor: Principal
    body: Body


def require_human_credential(request: Request) -> None:
    if not request.cookies.get(COOKIE_NAME) and request.headers.get('authorization'):
        raise ContractFailureError('FORBIDDEN')


def require_account_owner(request: Request) -> None:
    """Refuse a PC's or an author's credential where only the person may change their own settings."""
    if not request.cookies.get(COOKIE_NAME) and request.headers.get('authorization'):
        raise ContractFailureError('WRONG_OWNER')


async def authorize_write[Body](
    request: Request,
    db_sessions: SessionFactory,
    body: Body,
    *,
    permission: str | None = None,
    admin: bool = False,
    restricted_ok: bool = False,
    human_only: bool = False,
) -> AuthorizedWrite[Body]:
    if human_only:
        require_human_credential(request)
    async with open_request_session(db_sessions) as db:
        actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME), restricted_ok=restricted_ok)
        _require_tab_user(request, actor.account.id)
        if permission is not None:
            await sessions.require_permission(db, actor, permission, admin=admin)
    return AuthorizedWrite(actor, body)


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
