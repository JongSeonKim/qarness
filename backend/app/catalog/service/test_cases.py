from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.catalog import model as catalog_model
from backend.app.catalog.crud import projects as projects_crud
from backend.app.catalog.crud import test_cases as test_cases_crud
from backend.app.catalog.crud import tools as tools_crud
from backend.app.catalog.domain.projects import ToolReferenceMissingError as ToolReferenceMissingError
from backend.app.catalog.domain.test_cases import CaseContent as CaseContent
from backend.app.catalog.domain.test_cases import CaseListItem as CaseListItem
from backend.app.catalog.domain.test_cases import CaseView as CaseView
from backend.app.catalog.domain.test_cases import Definition as Definition
from backend.app.catalog.domain.test_cases import DefinitionTool as DefinitionTool
from backend.app.catalog.domain.test_cases import PinnedTool as PinnedTool
from backend.app.catalog.domain.test_cases import Step as Step
from backend.app.catalog.service import categories as categories_service
from backend.app.catalog.service import revisions

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def list_cases(db: AsyncSession, project_id: UUID) -> list[CaseListItem]:
    rows = await test_cases_crud.list_cases(db, project_id)
    tools_by_case: dict[UUID, list[PinnedTool]] = {}
    for tc_id, tool_id, name in await test_cases_crud.list_case_tools(db, project_id):
        tools_by_case.setdefault(tc_id, []).append(PinnedTool(tool_id, name))
    categories = await test_cases_crud.revision_categories(db, project_id, [head.id for head, _ in rows])
    return [
        CaseListItem(
            head.id,
            head.key,
            revision.name,
            revision.revision,
            revision.created_at,
            tuple(tools_by_case.get(head.id, ())),
            tuple(categories.get(head.id, ())),
        )
        for head, revision in rows
    ]


async def _case_view(
    db: AsyncSession,
    head: catalog_model.TestCase,
    revision: catalog_model.TestCaseRevision,
    categories: list[categories_service.CategoryRef],
) -> CaseView:
    steps, tool_ids = await test_cases_crud.case_details(db, head, revision.revision)
    content = CaseContent(
        revision.name,
        revision.outline_markdown,
        revision.exclusive_run,
        tuple(Step(step.title, step.body_markdown, step.step_no) for step in steps),
        tuple(tool_ids),
        tuple(category.id for category in categories),
    )
    return CaseView(
        head.id, head.key, revision.revision, content, revision.created_by, revision.created_at, tuple(categories)
    )


async def read_case(
    db: AsyncSession, project_id: UUID, case_id: UUID, *, revision: int | None = None
) -> CaseView | None:
    row = await test_cases_crud.case_revision(db, project_id, case_id, revision)
    if row is None:
        return None
    categories = await test_cases_crud.revision_categories(db, project_id, [case_id], revision=revision)
    return await _case_view(db, *row, categories.get(case_id, []))


async def create_case(db: AsyncSession, project_id: UUID, content: CaseContent, *, actor_id: UUID) -> CaseView:
    if any(step.step_no is not None for step in content.steps):
        raise ValueError('A new TC cannot reuse step numbers')
    categories = await categories_service.require_active(db, project_id, content.category_ids)
    head = catalog_model.TestCase(
        id=uuid4(),
        project_id=project_id,
        key=await projects_crud.issue_case_key(db, project_id),
        head_revision=0,
        last_step_no=0,
    )
    return await _save_case(db, head, content, categories, actor_id=actor_id)


async def update_case(
    db: AsyncSession,
    project_id: UUID,
    case_id: UUID,
    content: CaseContent,
    *,
    expected_revision: int,
    actor_id: UUID,
    keep_categories: bool = False,
) -> CaseView | None:
    row = await test_cases_crud.case_revision(db, project_id, case_id)
    if row is None:
        return None
    head, previous = row
    if head.head_revision != expected_revision:
        raise revisions.StaleRevisionError
    current = await test_cases_crud.revision_categories(db, project_id, [case_id])
    before = await _case_view(db, head, previous, current.get(case_id, []))
    if keep_categories:
        content = replace(content, category_ids=before.content.category_ids)
    categories = await categories_service.require_active(db, project_id, content.category_ids)
    if before.content == content:
        return before
    existing = {step.step_no for step in before.content.steps}
    supplied = [step.step_no for step in content.steps if step.step_no is not None]
    if len(supplied) != len(set(supplied)) or not existing.issuperset(supplied):
        raise ValueError('Invalid persistent step number')
    # A change of categories alone copies the base revision, so its Tools stay at the revisions it pinned.
    pinned = None
    if replace(before.content, category_ids=content.category_ids) == content:
        pinned = await test_cases_crud.pinned_tools(db, head, previous.revision)
    return await _save_case(db, head, content, categories, actor_id=actor_id, pinned=pinned)


async def _save_case(
    db: AsyncSession,
    head: catalog_model.TestCase,
    content: CaseContent,
    categories: tuple[categories_service.CategoryRef, ...],
    *,
    actor_id: UUID,
    pinned: dict[UUID, int] | None = None,
) -> CaseView:
    tool_revisions = pinned
    if tool_revisions is None:
        tool_revisions = await tools_crud.tool_revisions(db, head.project_id, content.tool_ids)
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
    links = [
        catalog_model.TestCaseCategory(
            project_id=head.project_id,
            tc_id=head.id,
            revision=version,
            category_id=category.id,
            category_name_at_save=category.name,
        )
        for category in categories
    ]
    await test_cases_crud.insert_case_revision(db, head, revision, steps, tools, links)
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
            content.category_ids,
        ),
        revision.created_by,
        revision.created_at,
        categories,
    )


async def page_cases(db: AsyncSession, project_id: UUID, after: UUID | None, limit: int) -> list[CaseView]:
    rows = await test_cases_crud.page_cases(db, project_id, after, limit)
    categories = await test_cases_crud.revision_categories(db, project_id, [head.id for head, _ in rows])
    return [await _case_view(db, head, rev, categories.get(head.id, [])) for head, rev in rows]


async def validate_case_tools(db: AsyncSession, project_id: UUID, tool_ids: tuple[UUID, ...]) -> None:
    if (await tools_crud.tool_revisions(db, project_id, tool_ids)).keys() != set(tool_ids):
        raise ToolReferenceMissingError


async def case_names(db: AsyncSession, ids: set[UUID]) -> dict[UUID, tuple[str, str]]:
    """Each TC's key and current name, of any project; the caller has checked who may read them."""
    if not ids:
        return {}
    return await test_cases_crud.case_names(db, ids)


async def case_labels(db: AsyncSession, project_id: UUID, ids: set[UUID] | None = None) -> list[tuple[UUID, str, str]]:
    if ids == set():
        return []
    return await test_cases_crud.case_labels(db, project_id, ids)


async def head_category_ids(db: AsyncSession, project_id: UUID) -> dict[UUID, list[UUID]]:
    return await test_cases_crud.head_category_ids(db, project_id)


async def lock_definition(db: AsyncSession, project_id: UUID, case_id: UUID) -> Definition:
    """Read a TC and the Tools it refers to as they stand, holding them until the transaction ends."""
    await test_cases_crud.lock_case(db, project_id, case_id)
    row = await test_cases_crud.case_revision(db, project_id, case_id)
    assert row is not None  # A round refers to a TC of its own project, and TCs are not removed.
    head, revision = row
    steps, tool_ids = await test_cases_crud.case_details(db, head, revision.revision)
    await test_cases_crud.lock_tools(db, project_id, tool_ids)
    tools = await test_cases_crud.pinned_tool_revisions(db, head, revision.revision)
    return Definition(
        head.key,
        revision.revision,
        revision.name,
        revision.outline_markdown,
        revision.exclusive_run,
        tuple(Step(step.title, step.body_markdown, step.step_no) for step in steps),
        tuple(
            DefinitionTool(
                tool.tool_id,
                tool.revision,
                tool.name,
                tool.purpose,
                tool.requires_browser_session,
                tool.body_markdown,
            )
            for tool in tools
        ),
    )
