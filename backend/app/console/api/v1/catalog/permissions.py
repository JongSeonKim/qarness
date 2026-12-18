from uuid import UUID

from fastapi import APIRouter

from backend.app.console.api.authorized_writes import ChangeProjectAssignmentsWrite, ChangeRoleWrite
from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.catalog import UserAccess
from backend.app.console.service import user_access
from backend.app.user.security.session import RequireOrigin, UserManager
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()


@router.get('/permissions', responses=CATALOG_ERRORS)
async def read_console_user_access(actor: UserManager, db: CurrentReadSession) -> list[UserAccess]:
    return await user_access.read_user_access(db)


@router.put('/users/{account_id}/projects', status_code=204, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def write_console_user_access(
    command: ChangeProjectAssignmentsWrite,
    sessions: CurrentSessionFactory,
    account_id: UUID,
    event_id: RequestId,
) -> None:
    await user_access.write_user_access(command.actor.identity, sessions, account_id, command.body, event_id)


@router.put('/users/{account_id}/role', status_code=204, dependencies=[RequireOrigin], responses=CATALOG_ERRORS)
async def write_console_user_role(
    command: ChangeRoleWrite,
    sessions: CurrentSessionFactory,
    account_id: UUID,
    event_id: RequestId,
) -> None:
    await user_access.write_user_role(command.actor.identity, sessions, account_id, command.body, event_id)
