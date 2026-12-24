from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import Text, cast, delete, func, select

from backend.app.execution.model.rounds import Round, RoundAssignee, RoundCase, RoundProfile

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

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


async def lock_affected(db: AsyncSession, user: UUID, *, shared: Collection[UUID]) -> list[tuple[UUID, UUID]]:
    stmt = (
        select(Round.project_id, Round.id)
        .join(RoundAssignee)
        .where(RoundAssignee.user_id == user, Round.status == 'in_progress')
        .order_by(Round.id)
    )
    if shared:
        # One pass in ID order over both kinds: taken in two passes they could deadlock with another writer.
        assigned = {key for _, key in await db.execute(stmt)}
        for key in sorted(assigned.union(shared)):
            await db.execute(select(Round.id).where(Round.id == key).with_for_update(read=key not in assigned))
    return [(project, key) for project, key in await db.execute(stmt.with_for_update(of=Round))]


async def lock_round(
    db: AsyncSession, project: UUID, key: UUID, *, read: bool = False, key_share: bool = False
) -> None:
    """FOR UPDATE by default, FOR NO KEY UPDATE with ``key_share`` and FOR SHARE with ``read``."""
    stmt = select(Round.id).where(Round.project_id == project, Round.id == key)
    await db.scalar(stmt.with_for_update(read=read, key_share=key_share))


async def update_round(
    db: AsyncSession,
    project: UUID,
    key: UUID,
    actor: UUID,
    now: datetime,
    *,
    cases: list[UUID],
    added: set[UUID],
    removed: set[UUID],
) -> None:
    row = (await db.scalars(select(Round).where(Round.id == key, Round.project_id == project))).one()
    row.version += 1
    row.last_activity_at = max(now, row.last_activity_at)
    if added or removed:
        row.assignee_version += 1
        await db.execute(delete(RoundAssignee).where(RoundAssignee.round_id == key, RoundAssignee.user_id.in_(removed)))
        db.add_all(RoundAssignee(round_id=key, user_id=user, assigned_by=actor, assigned_at=now) for user in added)
    db.add_all(RoundCase(id=uuid4(), project_id=project, round_id=key, tc_id=tc) for tc in cases)
    await db.flush()


async def participants(db: AsyncSession, user: UUID) -> list[tuple[UUID, UUID, UUID]]:
    membership = select(RoundAssignee.round_id).where(RoundAssignee.user_id == user)
    rows = await db.execute(
        select(Round.project_id, Round.created_by, RoundAssignee.user_id)
        .join(RoundAssignee)
        .where(Round.id.in_(membership), Round.status == 'in_progress')
    )
    return [(p, c, u) for p, c, u in rows]


def insert_profiles(db: AsyncSession, round_id: UUID, owner: UUID, choices: dict[str, UUID]) -> None:
    db.add_all(
        RoundProfile(round_id=round_id, owner_id=owner, role=role, profile_id=profile_id)
        for role, profile_id in choices.items()
    )


async def delete_profile(db: AsyncSession, round_id: UUID, owner: UUID, role: str) -> None:
    await db.execute(
        delete(RoundProfile).where(
            RoundProfile.round_id == round_id, RoundProfile.owner_id == owner, RoundProfile.role == role
        )
    )


async def profiles(db: AsyncSession, round_id: UUID, owner: UUID) -> list[RoundProfile]:
    return list(
        await db.scalars(select(RoundProfile).where(RoundProfile.round_id == round_id, RoundProfile.owner_id == owner))
    )
