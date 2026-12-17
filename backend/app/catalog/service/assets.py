from itertools import starmap
from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.catalog import model as catalog_model
from backend.app.catalog.crud import assets as assets_crud
from backend.app.catalog.crud import projects as projects_crud
from backend.app.catalog.domain.assets import CaseContent as CaseContent
from backend.app.catalog.domain.assets import CaseView as CaseView
from backend.app.catalog.domain.assets import Step as Step
from backend.app.catalog.domain.assets import ToolContent as ToolContent
from backend.app.catalog.domain.assets import ToolView as ToolView
from backend.app.catalog.domain.projects import StaleRevisionError as StaleRevisionError
from backend.app.catalog.domain.projects import ToolNameTakenError as ToolNameTakenError
from backend.app.catalog.domain.projects import ToolReferenceMissingError as ToolReferenceMissingError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def list_cases(db: AsyncSession, project_id: UUID) -> list[tuple[UUID, str, str, int]]:
    return [
        (head.id, head.key, revision.name, revision.revision)
        for head, revision in await assets_crud.list_cases(db, project_id)
    ]


async def list_tools(db: AsyncSession, project_id: UUID) -> list[ToolView]:
    return list(starmap(_tool_view, await assets_crud.list_tools(db, project_id)))


async def _case_view(
    db: AsyncSession, head: catalog_model.TestCase, revision: catalog_model.TestCaseRevision
) -> CaseView:
    steps, tool_ids = await assets_crud.case_details(db, head, revision.revision)
    content = CaseContent(
        revision.name,
        revision.outline_markdown,
        revision.exclusive_run,
        tuple(Step(step.title, step.body_markdown, step.step_no) for step in steps),
        tuple(tool_ids),
    )
    return CaseView(head.id, head.key, revision.revision, content)


def _tool_view(head: catalog_model.Tool, revision: catalog_model.ToolRevision) -> ToolView:
    content = ToolContent(revision.name, revision.purpose, revision.requires_browser_session, revision.body_markdown)
    return ToolView(head.id, head.key, revision.revision, content)


async def read_case(db: AsyncSession, project_id: UUID, case_id: UUID) -> CaseView | None:
    row = await assets_crud.case_revision(db, project_id, case_id)
    return await _case_view(db, *row) if row is not None else None


async def read_tool(db: AsyncSession, project_id: UUID, tool_id: UUID) -> ToolView | None:
    row = await assets_crud.tool_revision(db, project_id, tool_id)
    return _tool_view(*row) if row is not None else None


async def create_case(db: AsyncSession, project_id: UUID, content: CaseContent, *, actor_id: UUID) -> CaseView:
    if any(step.step_no is not None for step in content.steps):
        raise ValueError('A new TC cannot reuse step numbers')
    head = catalog_model.TestCase(
        id=uuid4(),
        project_id=project_id,
        key=await projects_crud.issue_case_key(db, project_id),
        head_revision=0,
        last_step_no=0,
    )
    return await _save_case(db, head, content, actor_id=actor_id)


async def update_case(
    db: AsyncSession, project_id: UUID, case_id: UUID, content: CaseContent, *, expected_revision: int, actor_id: UUID
) -> CaseView | None:
    row = await assets_crud.case_revision(db, project_id, case_id)
    if row is None:
        return None
    head, previous = row
    if head.head_revision != expected_revision:
        raise StaleRevisionError
    before = await _case_view(db, head, previous)
    if before.content == content:
        return before
    existing = {step.step_no for step in before.content.steps}
    supplied = [step.step_no for step in content.steps if step.step_no is not None]
    if len(supplied) != len(set(supplied)) or not existing.issuperset(supplied):
        raise ValueError('Invalid persistent step number')
    return await _save_case(db, head, content, actor_id=actor_id)


async def _save_case(
    db: AsyncSession, head: catalog_model.TestCase, content: CaseContent, *, actor_id: UUID
) -> CaseView:
    tool_revisions = await assets_crud.tool_revisions(db, head.project_id, content.tool_ids)
    if tool_revisions.keys() != set(content.tool_ids):
        raise ToolReferenceMissingError
    head.head_revision += 1
    version = head.head_revision
    revision = catalog_model.TestCaseRevision(
        tc_id=head.id,
        revision=version,
        name=content.name,
        outline_markdown=content.outline_markdown,
        exclusive_run=content.exclusive_run,
        created_by=actor_id,
    )
    steps = []
    for position, step in enumerate(content.steps, 1):
        step_no = step.step_no
        if step_no is None:
            head.last_step_no += 1
            step_no = head.last_step_no
        steps.append(
            catalog_model.TestCaseStep(
                tc_id=head.id,
                revision=version,
                position=position,
                step_no=step_no,
                title=step.title,
                body_markdown=step.body_markdown,
            )
        )
    tools = [
        catalog_model.TestCaseTool(
            project_id=head.project_id, tc_id=head.id, revision=version, tool_id=tool_id, tool_revision=tool_revision
        )
        for tool_id, tool_revision in tool_revisions.items()
    ]
    await assets_crud.insert_case_revision(db, head, revision, steps, tools)
    return CaseView(
        head.id,
        head.key,
        version,
        CaseContent(
            content.name,
            content.outline_markdown,
            content.exclusive_run,
            tuple(Step(step.title, step.body_markdown, step.step_no) for step in steps),
            content.tool_ids,
        ),
    )


async def create_tool(db: AsyncSession, project_id: UUID, content: ToolContent, *, actor_id: UUID) -> ToolView:
    tool = catalog_model.Tool(id=uuid4(), project_id=project_id, key=content.name, head_revision=0)
    return await _save_tool(db, tool, content, actor_id=actor_id)


async def update_tool(
    db: AsyncSession, project_id: UUID, tool_id: UUID, content: ToolContent, *, expected_revision: int, actor_id: UUID
) -> ToolView | None:
    row = await assets_crud.tool_revision(db, project_id, tool_id)
    if row is None:
        return None
    head, revision = row
    if head.head_revision != expected_revision:
        raise StaleRevisionError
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
    await assets_crud.insert_tool_revision(db, head, revision)
    return _tool_view(head, revision)
