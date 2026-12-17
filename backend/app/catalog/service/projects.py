from typing import TYPE_CHECKING

from backend.app.catalog.crud import projects

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def active_projects_exist(db: AsyncSession, project_ids: list[UUID]) -> bool:
    return not project_ids or await projects.lock_active_project_ids(db, project_ids) == set(project_ids)


async def active_project_summaries(db: AsyncSession, project_ids: list[UUID]) -> list[tuple[UUID, str, str]]:
    return await projects.list_active_project_summaries(db, project_ids) if project_ids else []
