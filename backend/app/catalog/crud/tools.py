from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.domain.projects import ToolNameTakenError
from backend.app.catalog.model import Tool, ToolRevision
from backend.database.errors import is_unique_violation

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy import Select

    from backend.database import AsyncSession


def _project_revisions(project_id: UUID, revision: int | None = None) -> Select[Tool, ToolRevision]:
    return (
        select(Tool, ToolRevision)
        .join(
            ToolRevision,
            (ToolRevision.tool_id == Tool.id)
            & (ToolRevision.revision == (Tool.head_revision if revision is None else revision)),
        )
        .where(Tool.project_id == project_id)
    )


async def list_tools(db: AsyncSession, project_id: UUID) -> list[tuple[Tool, ToolRevision]]:
    rows = await db.execute(_project_revisions(project_id).order_by(Tool.key, Tool.id))
    return [(head, revision) for head, revision in rows]


async def page_tools(
    db: AsyncSession, project_id: UUID, after: UUID | None, limit: int
) -> list[tuple[Tool, ToolRevision]]:
    query = _project_revisions(project_id)
    if after is not None:
        query = query.where(Tool.id > after)
    rows = await db.execute(query.order_by(Tool.id).limit(limit))
    return [(head, revision) for head, revision in rows]


async def tool_revision(
    db: AsyncSession, project_id: UUID, tool_id: UUID, revision: int | None = None
) -> tuple[Tool, ToolRevision] | None:
    row = (await db.execute(_project_revisions(project_id, revision).where(Tool.id == tool_id))).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def tool_revisions(db: AsyncSession, project_id: UUID, tool_ids: tuple[UUID, ...]) -> dict[UUID, int]:
    if not tool_ids:
        return {}
    rows = await db.execute(
        select(Tool.id, Tool.head_revision).where(Tool.project_id == project_id, Tool.id.in_(tool_ids))
    )
    return dict(rows.all())


async def insert_tool_revision(db: AsyncSession, head: Tool, revision: ToolRevision) -> None:
    db.add(head)
    try:
        await db.flush()
    except IntegrityError as exc:
        if not is_unique_violation(exc):
            raise
        raise ToolNameTakenError from None
    db.add(revision)
