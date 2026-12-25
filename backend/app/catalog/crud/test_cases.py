from typing import TYPE_CHECKING

from sqlalchemy import insert, literal, select, update

from backend.app.catalog.domain.categories import CategoryRef
from backend.app.catalog.model import (
    TcCategory,
    TestCase,
    TestCaseCategory,
    TestCaseRevision,
    TestCaseStep,
    TestCaseTool,
    Tool,
    ToolRevision,
)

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


async def pinned_tools(db: AsyncSession, head: TestCase, revision: int) -> dict[UUID, int]:
    rows = await db.execute(
        select(TestCaseTool.tool_id, TestCaseTool.tool_revision).where(
            TestCaseTool.project_id == head.project_id, TestCaseTool.tc_id == head.id, TestCaseTool.revision == revision
        )
    )
    return {row.tool_id: row.tool_revision for row in rows}


async def insert_case_revision(
    db: AsyncSession,
    head: TestCase,
    revision: TestCaseRevision,
    steps: list[TestCaseStep],
    tools: list[TestCaseTool],
    categories: list[TestCaseCategory],
) -> None:
    db.add(head)
    await db.flush()
    db.add(revision)
    await db.flush()
    db.add_all(steps)
    db.add_all(tools)
    db.add_all(categories)


async def revision_categories(
    db: AsyncSession, project_id: UUID, case_ids: list[UUID], *, revision: int | None = None
) -> dict[UUID, list[CategoryRef]]:
    """Read each TC's categories, ordered by ID.

    Current revisions show live names. A numbered revision shows the names it was saved with.
    """
    name = TcCategory.name if revision is None else TestCaseCategory.category_name_at_save
    rows = await db.execute(
        select(TestCaseCategory.tc_id, TestCaseCategory.category_id, name)
        .join(
            TestCase,
            (TestCase.project_id == TestCaseCategory.project_id) & (TestCase.id == TestCaseCategory.tc_id),
        )
        .join(
            TcCategory,
            (TcCategory.project_id == TestCaseCategory.project_id) & (TcCategory.id == TestCaseCategory.category_id),
        )
        .where(
            TestCaseCategory.project_id == project_id,
            TestCaseCategory.tc_id.in_(case_ids),
            TestCaseCategory.revision == (TestCase.head_revision if revision is None else revision),
        )
        .order_by(TestCaseCategory.tc_id, TestCaseCategory.category_id)
    )
    categories: dict[UUID, list[CategoryRef]] = {}
    for tc_id, category_id, label in rows:
        categories.setdefault(tc_id, []).append(CategoryRef(category_id, label))
    return categories


async def head_category_ids(db: AsyncSession, project_id: UUID) -> dict[UUID, list[UUID]]:
    rows = await db.execute(
        select(TestCaseCategory.tc_id, TestCaseCategory.category_id)
        .join(
            TestCase,
            (TestCase.project_id == TestCaseCategory.project_id)
            & (TestCase.id == TestCaseCategory.tc_id)
            & (TestCase.head_revision == TestCaseCategory.revision),
        )
        .where(TestCaseCategory.project_id == project_id)
        .order_by(TestCaseCategory.tc_id, TestCaseCategory.category_id)
    )
    categories: dict[UUID, list[UUID]] = {}
    for tc_id, category_id in rows:
        categories.setdefault(tc_id, []).append(category_id)
    return categories


async def save_heads_without_category(
    db: AsyncSession, project_id: UUID, category_id: UUID, actor_id: UUID
) -> tuple[int, int]:
    """Copy every current revision that has the category, without it, and advance those heads.

    Steps and pinned Tool revisions are copied as saved. Returns the numbers of revisions written and heads
    advanced.
    """
    heads = (
        select(TestCase.id, TestCase.head_revision)
        .join(
            TestCaseCategory,
            (TestCaseCategory.project_id == TestCase.project_id)
            & (TestCaseCategory.tc_id == TestCase.id)
            & (TestCaseCategory.revision == TestCase.head_revision),
        )
        .where(TestCase.project_id == project_id, TestCaseCategory.category_id == category_id)
        .subquery()
    )
    saved = await db.scalars(
        insert(TestCaseRevision)
        .from_select(
            ['tc_id', 'revision', 'name', 'outline_markdown', 'exclusive_run', 'created_by'],
            select(
                TestCaseRevision.tc_id,
                TestCaseRevision.revision + 1,
                TestCaseRevision.name,
                TestCaseRevision.outline_markdown,
                TestCaseRevision.exclusive_run,
                literal(actor_id),
            ).join(
                heads, (heads.c.id == TestCaseRevision.tc_id) & (heads.c.head_revision == TestCaseRevision.revision)
            ),
        )
        .returning(TestCaseRevision.tc_id)
    )
    written = len(saved.all())
    await db.execute(
        insert(TestCaseStep).from_select(
            ['tc_id', 'revision', 'position', 'step_no', 'title', 'body_markdown'],
            select(
                TestCaseStep.tc_id,
                TestCaseStep.revision + 1,
                TestCaseStep.position,
                TestCaseStep.step_no,
                TestCaseStep.title,
                TestCaseStep.body_markdown,
            ).join(heads, (heads.c.id == TestCaseStep.tc_id) & (heads.c.head_revision == TestCaseStep.revision)),
        )
    )
    await db.execute(
        insert(TestCaseTool).from_select(
            ['tc_id', 'revision', 'tool_id', 'tool_revision', 'project_id'],
            select(
                TestCaseTool.tc_id,
                TestCaseTool.revision + 1,
                TestCaseTool.tool_id,
                TestCaseTool.tool_revision,
                TestCaseTool.project_id,
            ).join(heads, (heads.c.id == TestCaseTool.tc_id) & (heads.c.head_revision == TestCaseTool.revision)),
        )
    )
    await db.execute(
        insert(TestCaseCategory).from_select(
            ['project_id', 'tc_id', 'revision', 'category_id', 'category_name_at_save'],
            select(
                TestCaseCategory.project_id,
                TestCaseCategory.tc_id,
                TestCaseCategory.revision + 1,
                TestCaseCategory.category_id,
                TcCategory.name,
            )
            .join(heads, (heads.c.id == TestCaseCategory.tc_id) & (heads.c.head_revision == TestCaseCategory.revision))
            .join(
                TcCategory,
                (TcCategory.project_id == TestCaseCategory.project_id)
                & (TcCategory.id == TestCaseCategory.category_id),
            )
            .where(TestCaseCategory.category_id != category_id),
        )
    )
    advanced = await db.scalars(
        update(TestCase)
        .where(TestCase.project_id == project_id, TestCase.id.in_(select(heads.c.id)))
        .values(head_revision=TestCase.head_revision + 1)
        .returning(TestCase.id)
        .execution_options(synchronize_session=False)
    )
    return written, len(advanced.all())


async def case_labels(db: AsyncSession, project_id: UUID, ids: set[UUID] | None) -> list[tuple[UUID, str, str]]:
    stmt = _project_revisions(project_id).with_only_columns(TestCase.id, TestCase.key, TestCaseRevision.name)
    if ids is not None:
        stmt = stmt.where(TestCase.id.in_(ids))
    return [tuple(row) for row in await db.execute(stmt.order_by(TestCase.key))]


async def case_names(db: AsyncSession, ids: set[UUID]) -> dict[UUID, tuple[str, str]]:
    rows = await db.execute(
        select(TestCase.id, TestCase.key, TestCaseRevision.name)
        .join(
            TestCaseRevision,
            (TestCaseRevision.tc_id == TestCase.id) & (TestCaseRevision.revision == TestCase.head_revision),
        )
        .where(TestCase.id.in_(ids))
    )
    return {case_id: (key, name) for case_id, key, name in rows}


async def lock_case(db: AsyncSession, project_id: UUID, case_id: UUID) -> None:
    """Keep the current revision of a TC from moving until the transaction ends."""
    await db.scalar(
        select(TestCase.id).where(TestCase.project_id == project_id, TestCase.id == case_id).with_for_update(read=True)
    )


async def lock_tools(db: AsyncSession, project_id: UUID, tool_ids: list[UUID]) -> None:
    await db.execute(
        select(Tool.id)
        .where(Tool.project_id == project_id, Tool.id.in_(tool_ids))
        .order_by(Tool.id)
        .with_for_update(read=True)
    )


async def pinned_tool_revisions(db: AsyncSession, head: TestCase, revision: int) -> list[ToolRevision]:
    return list(
        await db.scalars(
            select(ToolRevision)
            .join(
                TestCaseTool,
                (TestCaseTool.tool_id == ToolRevision.tool_id) & (TestCaseTool.tool_revision == ToolRevision.revision),
            )
            .where(
                TestCaseTool.project_id == head.project_id,
                TestCaseTool.tc_id == head.id,
                TestCaseTool.revision == revision,
            )
            .order_by(ToolRevision.tool_id)
        )
    )
