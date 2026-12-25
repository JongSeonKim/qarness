from typing import TYPE_CHECKING

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from backend.app.execution.crud import queue_changes
from backend.app.execution.model.dispatch import Assignment, DispatchTurn, Occupancy
from backend.app.execution.model.rounds import Round, RoundCase
from backend.app.execution.model.runs import Closure, Job, Run, RunProfile, Snapshot

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Row, Select

    from backend.database import AsyncSession

# Columns are selected rather than rows of the models, so that a second read sees what was committed in between.


def _givable[S: Select](query: S, roles: Sequence[str]) -> S:
    """Narrow a select of jobs to the work that may be given out now, whoever owns it.

    Work of a finished round or of a round whose targets need a test account is no candidate.
    """
    return (
        query
        .join(Run, Run.id == Job.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .where(
            Job.state == 'queued',
            Job.role.in_(roles),
            # A review follows a run that has already ended.
            or_(Job.role == 'review', Run.status == 'waiting'),
            Round.status == 'in_progress',
            Round.account_snapshot_ref == {},
        )
    )


async def queued(
    db: AsyncSession, owner_id: UUID, *, roles: Sequence[str], projects: Sequence[UUID] | None
) -> Sequence[Row[UUID, str, int, str | None, UUID, UUID, UUID, bool, dict[str, object] | None, bool]]:
    """The owner's work that may be given out now, in queue order; work outside ``projects`` is left out."""
    earlier = aliased(Run)
    cleanup_held = exists(
        select(Closure.run_id)
        .join(earlier, earlier.id == Closure.run_id)
        .where(earlier.case_id == Run.case_id, Closure.cause == 'cleanup', Closure.retry_open_at.is_(None))
    ).correlate(Run)
    columns = select(
        Job.id,
        Job.role,
        Job.queue_no,
        Job.wait_reason,
        Run.id.label('run_id'),
        Round.id.label('round_id'),
        Round.project_id,
        Snapshot.exclusive_run,
        RunProfile.snapshot.label('profile'),
        cleanup_held.label('cleanup_held'),
    ).select_from(Job)
    query = (
        _givable(columns, roles)
        .join(Snapshot, Snapshot.id == Run.snapshot_id)
        .outerjoin(RunProfile, and_(RunProfile.run_id == Run.id, RunProfile.role == Job.role))
        .where(Job.owner_id == owner_id)
        .order_by(Job.queue_no)
    )
    if projects is not None:
        query = query.where(Round.project_id.in_(projects))
    return (await db.execute(query)).all()


async def owners_with_queued(db: AsyncSession, owner_ids: Collection[UUID], *, roles: Sequence[str]) -> Sequence[UUID]:
    """Which of these owners have work that may be given out now, in one query."""
    query = _givable(select(Job.owner_id).select_from(Job), roles).where(Job.owner_id.in_(owner_ids)).distinct()
    return (await db.scalars(query.order_by(Job.owner_id))).all()


async def lock_rounds(db: AsyncSession, round_ids: Sequence[UUID]) -> None:
    """FOR SHARE, in ID order."""
    await db.execute(select(Round.id).where(Round.id.in_(round_ids)).order_by(Round.id).with_for_update(read=True))


async def held_tc(db: AsyncSession, owner_id: UUID) -> tuple[int, bool]:
    row = (
        await db.execute(
            select(func.count(), func.coalesce(func.bool_or(Occupancy.exclusive), False))
            .select_from(Occupancy)
            .join(Job, Job.id == Occupancy.job_id)
            .where(Occupancy.owner_id == owner_id, Occupancy.released_at.is_(None), Job.role == 'tc')
        )
    ).one()
    return row[0], row[1]


async def last_role(db: AsyncSession, owner_id: UUID) -> str | None:
    return await db.scalar(select(DispatchTurn.role).where(DispatchTurn.owner_id == owner_id))


async def save_turn(db: AsyncSession, owner_id: UUID, role: str) -> None:
    await db.execute(
        insert(DispatchTurn)
        .values(owner_id=owner_id, role=role)
        .on_conflict_do_update(index_elements=['owner_id'], set_={'role': role})
    )


async def job_spec(db: AsyncSession, job_id: UUID) -> dict[str, object]:
    spec = await db.scalar(select(Job.spec).where(Job.id == job_id))
    assert spec is not None
    return spec


async def next_assignment_no(db: AsyncSession, job_id: UUID) -> int:
    return (await db.scalar(select(func.max(Assignment.no)).where(Assignment.job_id == job_id)) or 0) + 1


async def insert_assignment(db: AsyncSession, assignment: Assignment, occupancy: Occupancy) -> None:
    db.add(assignment)
    await db.flush()
    db.add(occupancy)
    await db.flush()


async def set_job(db: AsyncSession, job_id: UUID, *, state: str, wait_reason: str | None) -> None:
    await db.execute(update(Job).where(Job.id == job_id).values(state=state, wait_reason=wait_reason))


async def bump_run(db: AsyncSession, run_id: UUID) -> int:
    version = await db.scalar(
        update(Run).where(Run.id == run_id).values(version=Run.version + 1).returning(Run.version)
    )
    assert version is not None
    return version


async def unstarted(
    db: AsyncSession, owner_id: UUID, generation: int
) -> Sequence[Row[UUID, UUID, int, dict[str, object], UUID]]:
    """What this generation of the PC was given and not yet allowed to start, in queue order."""
    return (
        await db.execute(
            select(Job.id, Job.run_id, Assignment.no, Job.spec, Round.project_id)
            .join(Assignment, Assignment.job_id == Job.id)
            .join(Run, Run.id == Job.run_id)
            .join(RoundCase, RoundCase.id == Run.case_id)
            .join(Round, Round.id == RoundCase.round_id)
            .where(
                Job.owner_id == owner_id,
                Job.state == 'assigned',
                Assignment.generation == generation,
                Assignment.closed_at.is_(None),
                or_(Job.role == 'review', Run.status == 'waiting'),
            )
            .order_by(Job.queue_no)
        )
    ).all()


async def open_offers(
    db: AsyncSession, owner_id: UUID, *, before: int | None = None, job_id: UUID | None = None
) -> Sequence[Row[UUID, str, int, str | None, UUID, str, UUID, UUID]]:
    """The owner's offers that are open and not yet allowed to start, with the run and round of each.

    ``before`` keeps those of earlier generations of the PC, ``job_id`` the one of that job.
    """
    query = (
        select(
            Job.id,
            Job.role,
            Assignment.no,
            Assignment.daemon_state,
            Run.id.label('run_id'),
            Run.status,
            Round.id.label('round_id'),
            Round.project_id,
        )
        .join(Assignment, Assignment.job_id == Job.id)
        .join(Run, Run.id == Job.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .outerjoin(Closure, Closure.run_id == Run.id)
        .where(
            Job.owner_id == owner_id,
            or_(Job.state == 'assigned', Closure.cause == 'waiting_cancelled'),
            Assignment.closed_at.is_(None),
        )
        .order_by(Run.id)
    )
    if before is not None:
        query = query.where(Assignment.generation < before)
    if job_id is not None:
        query = query.where(Job.id == job_id)
    return (await db.execute(query)).all()


async def close_assignment(db: AsyncSession, job_id: UUID, no: int, now: datetime, *, closed_by: str) -> None:
    await db.execute(
        update(Assignment)
        .where(Assignment.job_id == job_id, Assignment.no == no)
        .values(closed_at=now, closed_by=closed_by)
    )
    await release_occupancy(db, job_id, no, now)


async def release_occupancy(db: AsyncSession, job_id: UUID, no: int, now: datetime) -> None:
    # A slot freed earlier, when the run ended before its offer was closed, keeps that time.
    owner_id = await db.scalar(
        update(Occupancy)
        .where(Occupancy.job_id == job_id, Occupancy.assignment_no == no, Occupancy.released_at.is_(None))
        .values(released_at=now)
        .returning(Occupancy.owner_id)
    )
    if owner_id is not None:
        queue_changes.note(db, owner_id)
