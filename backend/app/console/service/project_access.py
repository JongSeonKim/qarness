from typing import TYPE_CHECKING

from backend.app.catalog.service import projects
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.user.service.sessions import Principal
    from backend.database import AsyncSession


async def project_for(
    db: AsyncSession, actor: Principal, project_id: UUID, *, lock: bool = False
) -> projects.ProjectRecord:
    scope = await user_sessions.authorized_project_scope(db, actor, project_id)
    project = await projects.read_project(db, project_id, scope, lock=lock)
    if project is None:
        raise ContractFailureError('NOT_FOUND')
    return project


async def require_qa(db: AsyncSession, actor: Principal, *, write: bool = False, lookup: bool = False) -> bool:
    """Require QA access to rounds and runs, and report whether the person may also change them.

    A lookup of a stored request answers as if it did not exist.
    """
    permissions = await user_sessions.effective_permissions(db, actor)
    if 'console.qa.read' not in permissions or (write and 'console.qa.write' not in permissions):
        raise ContractFailureError('NOT_FOUND' if lookup else 'SCOPE_DENIED')
    return 'console.qa.write' in permissions
