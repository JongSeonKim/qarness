from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.domain.projects import ToolNameTakenError
from backend.app.catalog.model import TestCase, TestCaseRevision, TestCaseStep, TestCaseTool, Tool, ToolRevision
from backend.database.errors import is_unique_violation

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def list_cases(db: AsyncSession, project_id: UUID) -> list[tuple[TestCase, TestCaseRevision]]:
    rows = await db.execute(
        select(TestCase, TestCaseRevision)
        .join(
            TestCaseRevision,
            (TestCaseRevision.tc_id == TestCase.id) & (TestCaseRevision.revision == TestCase.head_revision),
        )
        .where(TestCase.project_id == project_id)
        .order_by(TestCase.key, TestCase.id)
    )
    return [(head, revision) for head, revision in rows]


async def list_tools(db: AsyncSession, project_id: UUID) -> list[tuple[Tool, ToolRevision]]:
    rows = await db.execute(
        select(Tool, ToolRevision)
        .join(
            ToolRevision,
            (ToolRevision.tool_id == Tool.id) & (ToolRevision.revision == Tool.head_revision),
        )
        .where(Tool.project_id == project_id)
        .order_by(Tool.key, Tool.id)
    )
    return [(head, revision) for head, revision in rows]


async def case_revision(db: AsyncSession, project_id: UUID, case_id: UUID) -> tuple[TestCase, TestCaseRevision] | None:
    row = (
        await db.execute(
            select(TestCase, TestCaseRevision)
            .join(
                TestCaseRevision,
                (TestCaseRevision.tc_id == TestCase.id) & (TestCaseRevision.revision == TestCase.head_revision),
            )
            .where(TestCase.project_id == project_id, TestCase.id == case_id)
        )
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def tool_revision(db: AsyncSession, project_id: UUID, tool_id: UUID) -> tuple[Tool, ToolRevision] | None:
    row = (
        await db.execute(
            select(Tool, ToolRevision)
            .join(
                ToolRevision,
                (ToolRevision.tool_id == Tool.id) & (ToolRevision.revision == Tool.head_revision),
            )
            .where(Tool.project_id == project_id, Tool.id == tool_id)
        )
    ).one_or_none()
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


async def tool_revisions(db: AsyncSession, project_id: UUID, tool_ids: tuple[UUID, ...]) -> dict[UUID, int]:
    if not tool_ids:
        return {}
    rows = await db.execute(
        select(Tool.id, Tool.head_revision).where(Tool.project_id == project_id, Tool.id.in_(tool_ids))
    )
    return dict(rows.all())


async def insert_case_revision(
    db: AsyncSession, head: TestCase, revision: TestCaseRevision, steps: list[TestCaseStep], tools: list[TestCaseTool]
) -> None:
    db.add(head)
    await db.flush()
    db.add(revision)
    await db.flush()
    db.add_all(steps)
    db.add_all(tools)


async def insert_tool_revision(db: AsyncSession, head: Tool, revision: ToolRevision) -> None:
    db.add(head)
    try:
        await db.flush()
    except IntegrityError as exc:
        if not is_unique_violation(exc):
            raise
        raise ToolNameTakenError from None
    db.add(revision)
