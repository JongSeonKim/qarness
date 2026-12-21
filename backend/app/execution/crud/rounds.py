from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import Text, cast, func, select

from backend.app.execution.model.rounds import Round, RoundAssignee, RoundCase

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def next_number(db: AsyncSession, project_id: UUID) -> int:
    return (await db.scalar(select(func.max(Round.no)).where(Round.project_id == project_id)) or 0) + 1


async def insert(db: AsyncSession, row: Round, users: list[UUID], cases: list[UUID]) -> None:
    db.add(row)
    await db.flush()
    db.add_all(
        RoundAssignee(round_id=row.id, user_id=user, assigned_at=row.created_at, assigned_by=row.created_by)
        for user in users
    )
    db.add_all(RoundCase(id=uuid4(), project_id=row.project_id, round_id=row.id, tc_id=tc) for tc in cases)
    await db.flush()


async def read(db: AsyncSession, project_id: UUID, search: str, round_id: UUID | None) -> list[tuple[Round, int]]:
    count = (
        select(func.count())
        .select_from(RoundCase)
        .where(RoundCase.round_id == Round.id, RoundCase.project_id == project_id)
        .scalar_subquery()
    )
    stmt = select(Round, count).where(Round.project_id == project_id)
    if round_id is not None:
        stmt = stmt.where(Round.id == round_id)
    elif search:
        stmt = stmt.where(
            Round.name.icontains(search, autoescape=True) | cast(Round.no, Text).contains(search, autoescape=True)
        )
    return [(row, n) for row, n in await db.execute(stmt.order_by(Round.no.desc()))]


async def assignees(db: AsyncSession, project_id: UUID, ids: list[UUID]) -> dict[UUID, list[UUID]]:
    result: dict[UUID, list[UUID]] = {}
    rows = await db.execute(
        select(RoundAssignee.round_id, RoundAssignee.user_id)
        .join(Round)
        .where(Round.project_id == project_id, RoundAssignee.round_id.in_(ids))
        .order_by(RoundAssignee.user_id)
    )
    for key, user in rows:
        result.setdefault(key, []).append(user)
    return result


async def case_ids(db: AsyncSession, project_id: UUID, round_id: UUID) -> set[UUID]:
    return set(
        await db.scalars(
            select(RoundCase.tc_id).where(RoundCase.project_id == project_id, RoundCase.round_id == round_id)
        )
    )


async def project(db: AsyncSession, round_id: UUID, scope: list[UUID] | None) -> UUID | None:
    stmt = select(Round.project_id).where(Round.id == round_id)
    if scope is not None:
        stmt = stmt.where(Round.project_id.in_(scope))
    return await db.scalar(stmt)
