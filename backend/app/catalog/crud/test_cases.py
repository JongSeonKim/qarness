from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.catalog.model import TestCase, TestCaseRevision, TestCaseStep, TestCaseTool, ToolRevision

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy import Select

    from backend.database import AsyncSession


def _project_revisions(project_id: UUID, revision: int | None = None) -> Select[TestCase, TestCaseRevision]:
    return (
        select(TestCase, TestCaseRevision)
        .join(
            TestCaseRevision,
            (TestCaseRevision.tc_id == TestCase.id)
            & (TestCaseRevision.revision == (TestCase.head_revision if revision is None else revision)),
        )
        .where(TestCase.project_id == project_id)
    )


async def active_categories(db: AsyncSession, project_id: UUID) -> list[str]:
    category = TestCaseRevision.category
    query = _project_revisions(project_id).with_only_columns(category).where(category.is_not(None)).distinct()
    return [value for value in await db.scalars(query) if value is not None]


async def list_cases(db: AsyncSession, project_id: UUID) -> list[tuple[TestCase, TestCaseRevision]]:
    rows = await db.execute(_project_revisions(project_id).order_by(TestCase.key, TestCase.id))
    return [(head, revision) for head, revision in rows]


async def list_case_tools(db: AsyncSession, project_id: UUID) -> list[tuple[UUID, UUID, str]]:
    rows = await db.execute(
        select(TestCaseTool.tc_id, TestCaseTool.tool_id, ToolRevision.name)
        .join(
            TestCase,
            (TestCase.id == TestCaseTool.tc_id) & (TestCase.project_id == TestCaseTool.project_id),
        )
        .join(
            ToolRevision,
            (ToolRevision.tool_id == TestCaseTool.tool_id) & (ToolRevision.revision == TestCaseTool.tool_revision),
        )
        .where(
            TestCaseTool.project_id == project_id,
            TestCase.project_id == project_id,
            TestCaseTool.revision == TestCase.head_revision,
        )
        .order_by(ToolRevision.name, TestCaseTool.tool_id)
    )
    return [(tc_id, tool_id, name) for tc_id, tool_id, name in rows]


async def page_cases(
    db: AsyncSession, project_id: UUID, after: UUID | None, limit: int
) -> list[tuple[TestCase, TestCaseRevision]]:
    query = _project_revisions(project_id)
    if after is not None:
        query = query.where(TestCase.id > after)
    rows = await db.execute(query.order_by(TestCase.id).limit(limit))
    return [(head, revision) for head, revision in rows]


async def case_revision(
    db: AsyncSession, project_id: UUID, case_id: UUID, revision: int | None = None
) -> tuple[TestCase, TestCaseRevision] | None:
    row = (await db.execute(_project_revisions(project_id, revision).where(TestCase.id == case_id))).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def case_details(db: AsyncSession, head: TestCase, revision: int) -> tuple[list[TestCaseStep], list[UUID]]:
    steps = await db.scalars(
        select(TestCaseStep)
        .where(TestCaseStep.tc_id == head.id, TestCaseStep.revision == revision)
        .order_by(TestCaseStep.position)
    )
    tools = await db.scalars(
        select(TestCaseTool.tool_id)
        .where(
            TestCaseTool.project_id == head.project_id, TestCaseTool.tc_id == head.id, TestCaseTool.revision == revision
        )
        .order_by(TestCaseTool.tool_id)
    )
    return list(steps), list(tools)


async def insert_case_revision(
    db: AsyncSession, head: TestCase, revision: TestCaseRevision, steps: list[TestCaseStep], tools: list[TestCaseTool]
) -> None:
    db.add(head)
    await db.flush()
    db.add(revision)
    await db.flush()
    db.add_all(steps)
    db.add_all(tools)


async def case_labels(
    db: AsyncSession, project_id: UUID, ids: set[UUID] | None
) -> list[tuple[UUID, str, str, str | None]]:
    stmt = _project_revisions(project_id).with_only_columns(
        TestCase.id, TestCase.key, TestCaseRevision.name, TestCaseRevision.category
    )
    if ids is not None:
        stmt = stmt.where(TestCase.id.in_(ids))
    return [tuple(row) for row in await db.execute(stmt.order_by(TestCase.key))]
