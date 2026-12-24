from typing import TYPE_CHECKING

from sqlalchemy import select, update

from backend.app.execution.model.dispatch import Assignment, Launch
from backend.app.execution.model.rounds import Round, RoundCase
from backend.app.execution.model.runs import Closure, Job, Run, Stop

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Row

    from backend.database import AsyncSession


async def target(db: AsyncSession, run_id: UUID) -> Row | None:
    """The run's requester, project, round and TC job, without locking anything."""
    return (
        await db.execute(
            select(
                Run.id.label('run_id'),
                Run.attempt,
                Run.status,
                Run.requester_id,
                Round.id.label('round_id'),
                Round.project_id,
                Job.id.label('job_id'),
            )
            .select_from(Run)
            .join(RoundCase, RoundCase.id == Run.case_id)
            .join(Round, Round.id == RoundCase.round_id)
            .join(Job, (Job.run_id == Run.id) & (Job.role == 'tc'))
            .where(Run.id == run_id)
        )
    ).one_or_none()


async def lock_run(db: AsyncSession, run_id: UUID) -> Run | None:
    return await db.scalar(select(Run).where(Run.id == run_id).with_for_update())


async def lock_job(db: AsyncSession, job_id: UUID) -> Job | None:
    return await db.scalar(select(Job).where(Job.id == job_id).with_for_update())


async def lock_open_assignment(db: AsyncSession, job_id: UUID) -> Assignment | None:
    return await db.scalar(
        select(Assignment).where(Assignment.job_id == job_id, Assignment.closed_at.is_(None)).with_for_update()
    )


async def lock_assignment(db: AsyncSession, job_id: UUID, no: int) -> Assignment | None:
    return await db.scalar(select(Assignment).where(Assignment.job_id == job_id, Assignment.no == no).with_for_update())


async def launch_state(db: AsyncSession, job_id: UUID) -> tuple[bool, str | None]:
    row = (await db.execute(select(Launch.id, Launch.exit_state).where(Launch.job_id == job_id))).first()
    return (row is not None, row.exit_state if row is not None else None)


async def lock_stop(db: AsyncSession, run_id: UUID) -> Stop | None:
    return await db.scalar(select(Stop).where(Stop.run_id == run_id).with_for_update())


async def insert_stop(db: AsyncSession, row: Stop) -> None:
    db.add(row)
    await db.flush()


async def record_stop_received(db: AsyncSession, run_id: UUID, now: datetime) -> bool:
    """Record the first time a stop was received; return whether this call recorded it."""
    found = await db.scalar(
        update(Stop)
        .where(Stop.run_id == run_id, Stop.received_at.is_(None))
        .values(received_at=now)
        .returning(Stop.run_id)
    )
    return found is not None


async def cancelled_offers(db: AsyncSession, owner_id: UUID, generation: int) -> Sequence[Row]:
    """Open offers whose run was cancelled before it started."""
    return (
        await db.execute(
            select(Job.id.label('job_id'), Assignment.no)
            .join(Assignment, Assignment.job_id == Job.id)
            .join(Run, Run.id == Job.run_id)
            .join(Closure, Closure.run_id == Run.id)
            .where(
                Job.owner_id == owner_id,
                Assignment.generation == generation,
                Assignment.closed_at.is_(None),
                Closure.cause == 'waiting_cancelled',
            )
        )
    ).all()
