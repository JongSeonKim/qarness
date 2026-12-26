from itertools import starmap
from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.catalog import model as catalog_model
from backend.app.catalog.crud import tools as tools_crud
from backend.app.catalog.domain.projects import ToolNameTakenError as ToolNameTakenError
from backend.app.catalog.domain.tools import ToolContent as ToolContent
from backend.app.catalog.domain.tools import ToolListItem as ToolListItem
from backend.app.catalog.domain.tools import ToolView as ToolView
from backend.app.catalog.service import revisions

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def list_tools(db: AsyncSession, project_id: UUID) -> list[ToolListItem]:
    return [
        ToolListItem(_tool_view(head, revision), used_by_tc_count)
        for head, revision, used_by_tc_count in await tools_crud.list_tools(db, project_id)
    ]


def _tool_view(head: catalog_model.Tool, revision: catalog_model.ToolRevision) -> ToolView:
    content = ToolContent(revision.name, revision.purpose, revision.requires_browser_session, revision.body_markdown)
    return ToolView(head.id, revision.name, revision.revision, content, revision.created_by, revision.created_at)


async def tool_exists(db: AsyncSession, project_id: UUID, tool_id: UUID) -> bool:
    return bool(await tools_crud.tool_revisions(db, project_id, (tool_id,)))


async def read_tool(
    db: AsyncSession, project_id: UUID, tool_id: UUID, *, revision: int | None = None
) -> ToolView | None:
    row = await tools_crud.tool_revision(db, project_id, tool_id, revision)
    return _tool_view(*row) if row is not None else None


async def create_tool(db: AsyncSession, project_id: UUID, content: ToolContent, *, actor_id: UUID) -> ToolView:
    tool = catalog_model.Tool(id=uuid4(), project_id=project_id, key=content.name, head_revision=0)
    return await _save_tool(db, tool, content, actor_id=actor_id)


async def update_tool(
    db: AsyncSession, project_id: UUID, tool_id: UUID, content: ToolContent, *, expected_revision: int, actor_id: UUID
) -> ToolView | None:
    row = await tools_crud.tool_revision(db, project_id, tool_id)
    if row is None:
        return None
    head, revision = row
    if head.head_revision != expected_revision:
        raise revisions.StaleRevisionError
    before = _tool_view(head, revision)
    return before if before.content == content else await _save_tool(db, head, content, actor_id=actor_id)


async def _save_tool(db: AsyncSession, head: catalog_model.Tool, content: ToolContent, *, actor_id: UUID) -> ToolView:
    head.key = content.name
    head.head_revision += 1
    revision = catalog_model.ToolRevision(
        tool_id=head.id,
        revision=head.head_revision,
        name=content.name,
        purpose=content.purpose,
        requires_browser_session=content.requires_browser_session,
        body_markdown=content.body_markdown,
        created_by=actor_id,
    )
    await tools_crud.insert_tool_revision(db, head, revision)
    return _tool_view(head, revision)


async def page_tools(db: AsyncSession, project_id: UUID, after: UUID | None, limit: int) -> list[ToolView]:
    return list(starmap(_tool_view, await tools_crud.page_tools(db, project_id, after, limit)))
