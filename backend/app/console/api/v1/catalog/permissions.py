from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import ChangeRole, ProjectAssignments, UserAccess
from backend.app.console.service import user_access
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/permissions', responses=CATALOG_ERRORS)
async def read_console_user_access(
    actor: Annotated[Principal, Depends(requires_read('console.user.manage', admin=True))], db: CurrentReadSession
) -> list[UserAccess]:
    return await user_access.read_user_access(db)


@router.put('/users/{account_id}/projects', status_code=204, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def write_console_user_access(
    actor: Annotated[Principal, Depends(requires('console.user.manage', admin=True))],
    account_id: UUID,
    body: ProjectAssignments,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> None:
    await user_access.write_user_access(actor.identity, sessions, account_id, body, event_id)


@router.put('/users/{account_id}/role', status_code=204, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def write_console_user_role(
    actor: Annotated[Principal, Depends(requires('console.user.manage', admin=True))],
    account_id: UUID,
    body: ChangeRole,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> None:
    await user_access.write_user_role(actor.identity, sessions, account_id, body, event_id)
