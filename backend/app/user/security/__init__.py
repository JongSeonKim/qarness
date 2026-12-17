from dataclasses import dataclass
from functools import partial
from inspect import Parameter, Signature, signature
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import Depends, Request

from backend.app.user.service import sessions
from backend.app.user.service.sessions import Principal, SessionIdentity
from backend.common.exception.contract_failure import ContractFailureError
from backend.common.http import COOKIE_NAME
from backend.core.conf import settings
from backend.core.origin import normalized_origin
from backend.database.db import CurrentReadSession, CurrentSessionFactory, open_request_session

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from types import UnionType

    from fastapi.params import Depends as Dependency

    from backend.database import AsyncSession

_USER_HEADER = 'X-QA-User'


def _require_origin(request: Request) -> None:
    allowed = settings.PUBLIC_ORIGIN or f'http://{settings.WEB_HOST}:59010'
    values = request.headers.getlist('origin')
    if len(values) != 1 or normalized_origin(values[0]) != allowed:
        raise ContractFailureError('ORIGIN_MISMATCH')


def _require_tab_user(request: Request, account_id: UUID) -> None:
    if request.headers.getlist(_USER_HEADER) != [str(account_id)]:
        raise ContractFailureError('FORBIDDEN')


RequireOrigin = Depends(_require_origin)


async def _current_actor(request: Request, db: CurrentReadSession) -> Principal:
    return await sessions.authenticate(db, request.cookies.get(COOKIE_NAME))


CurrentActor = Annotated[Principal, Depends(_current_actor)]


def _permitted(code: str, *, admin: bool = False) -> Callable[[Principal, AsyncSession], Awaitable[Principal]]:
    async def actor_for_permission(actor: CurrentActor, db: CurrentReadSession) -> Principal:
        await sessions.require_permission(db, actor, code, admin=admin)
        return actor

    return actor_for_permission


QAReader = Annotated[Principal, Depends(_permitted('console.qa.read'))]
ProjectManager = Annotated[Principal, Depends(_permitted('console.project.manage', admin=True))]
UserManager = Annotated[Principal, Depends(_permitted('console.user.manage', admin=True))]
SystemReader = Annotated[Principal, Depends(_permitted('console.system.read', admin=True))]


async def _project_reader(request: Request, db: CurrentReadSession, project_id: UUID) -> Principal:
    actor = await _current_actor(request, db)
    await sessions.require_permission(db, actor, 'console.qa.read')
    if actor.role != 'admin' and project_id not in await sessions.assigned_projects(db, actor.account.id):
        raise ContractFailureError('NOT_FOUND')
    return actor


async def _project_item_reader(request: Request, db: CurrentReadSession, project_id: UUID, item_id: UUID) -> Principal:
    return await _project_reader(request, db, project_id)


ProjectReader = Annotated[Principal, Depends(_project_reader)]
ProjectItemReader = Annotated[Principal, Depends(_project_item_reader)]


@dataclass(frozen=True, slots=True)
class AuthorizedWrite[Body]:
    actor: Principal
    body: Body


def _writer_dependency(
    body_schema: type | UnionType,
    *path_ids: str,
    permission: str | None = None,
    admin: bool = False,
    restricted_ok: bool = False,
) -> Dependency:
    async def authorize(
        request: Request, db_sessions: CurrentSessionFactory, body: object, **_path_ids: UUID
    ) -> AuthorizedWrite[object]:
        async with open_request_session(db_sessions) as db:
            actor = await sessions.authenticate(db, request.cookies.get(COOKIE_NAME), restricted_ok=restricted_ok)
            _require_tab_user(request, actor.account.id)
            if permission is not None:
                await sessions.require_permission(db, actor, permission, admin=admin)
        return AuthorizedWrite(actor, body)

    # FastAPI validates this dependency's body and path fields before invoking it.
    # Keeping the fields and authentication here preserves 422 before 401.
    parameters = signature(authorize).parameters
    authorize.__signature__ = Signature(  # ty: ignore[missing-attribute]
        [
            parameters['request'],
            parameters['db_sessions'],
            parameters['body'].replace(annotation=body_schema),
            *(Parameter(name, Parameter.KEYWORD_ONLY, annotation=UUID) for name in path_ids),
        ]
    )
    return Depends(authorize)


PasswordWriter = partial(_writer_dependency, restricted_ok=True)
CatalogWriter = partial(_writer_dependency, permission='console.qa.write')
UserManagerWriter = partial(_writer_dependency, permission='console.user.manage', admin=True)
ProjectManagerWriter = partial(_writer_dependency, permission='console.project.manage', admin=True)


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
