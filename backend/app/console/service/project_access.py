from typing import TYPE_CHECKING

from backend.app.catalog.service import projects
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession


async def project_scope(db: AsyncSession, actor: Principal) -> list[UUID] | None:
    return await user_sessions.project_scope(db, actor)


async def project_for(
    db: AsyncSession, actor: Principal, project_id: UUID, *, lock: bool = False
) -> projects.ProjectRecord:
    project = await projects.read_project(db, project_id, await project_scope(db, actor), lock=lock)
    if project is None:
        raise ContractFailureError('NOT_FOUND')
    return project


async def recheck_write_permission(
    identity: SessionIdentity, db: AsyncSession, permission: str, *, admin: bool = False
) -> Principal:
    actor = await user_sessions.recheck_session(db, identity)
    await user_sessions.require_permission(db, actor, permission, admin=admin)
    return actor
