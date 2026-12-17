from typing import Annotated
from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import ChangeRole, ProjectAssignments, UserAccess
from backend.app.console.service import project_catalog
from backend.app.user.security import AuthorizedWrite, RequireOrigin, UserManager, UserManagerWriter
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()
AssignmentsWrite = Annotated[AuthorizedWrite[ProjectAssignments], UserManagerWriter(ProjectAssignments, 'account_id')]
RoleWrite = Annotated[AuthorizedWrite[ChangeRole], UserManagerWriter(ChangeRole, 'account_id')]


@router.get('/permissions', responses=CATALOG_ERRORS)
async def read_console_user_access(actor: UserManager, db: CurrentReadSession) -> list[UserAccess]:
    return await project_catalog.read_user_access(db)


@router.put('/users/{account_id}/projects', status_code=204, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def write_console_user_access(
    command: AssignmentsWrite,
    sessions: CurrentSessionFactory,
    account_id: UUID,
    event_id: RequestId,
) -> None:
    await project_catalog.write_user_access(command.actor.identity, sessions, account_id, command.body, event_id)


@router.put('/users/{account_id}/role', status_code=204, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def write_console_user_role(
    command: RoleWrite,
    sessions: CurrentSessionFactory,
    account_id: UUID,
    event_id: RequestId,
) -> None:
    await project_catalog.write_user_role(command.actor.identity, sessions, account_id, command.body, event_id)
