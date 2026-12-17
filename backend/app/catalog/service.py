from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.catalog.model import Project

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


async def active_projects_exist(db: AsyncSession, project_ids: list[UUID]) -> bool:
    if not project_ids:
        return True
    projects = await db.scalars(
        select(Project.id)
        .where(Project.id.in_(project_ids), Project.retired_at.is_(None))
        .order_by(Project.id)
        .with_for_update(read=True)
    )
    return set(projects) == set(project_ids)


async def active_project_summaries(db: AsyncSession, project_ids: list[UUID]) -> list[tuple[UUID, str, str]]:
    if not project_ids:
        return []
    return [
        (project_id, key, name)
        for project_id, key, name in await db.execute(
            select(Project.id, Project.project_key, Project.name)
            .where(Project.id.in_(project_ids), Project.retired_at.is_(None))
            .order_by(Project.name, Project.id)
        )
    ]
