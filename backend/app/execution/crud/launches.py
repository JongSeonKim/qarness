from typing import TYPE_CHECKING

from sqlalchemy import false, func, select, tuple_, update

from backend.app.execution.model.dispatch import Assignment, Launch
from backend.app.execution.model.rounds import Round, RoundCase
from backend.app.execution.model.runs import Closure, Job, Run, Stop

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Row, Select
    from sqlalchemy.orm import InstrumentedAttribute
    from sqlalchemy.sql.elements import Label

    from backend.database import AsyncSession

# Assignment numbers are stored as 32-bit integers; a larger one names no offer.
_LAST_ASSIGNMENT_NO = 2**31 - 1

# Columns are selected rather than rows of the models, so that a second read sees what was committed in between.


def _offer_columns() -> tuple[InstrumentedAttribute | Label, ...]:
    return (
        Job.id.label('job_id'),
        Job.run_id,
        Job.spec_fingerprint,
        Job.spec['provider'].astext.label('assigned_provider'),
        Assignment.no,
        Assignment.profile_id,
        Assignment.device_id,
        Assignment.generation,
        Assignment.provider,
        Assignment.requested_model,
        Assignment.start_request_id,
        Assignment.start_decision,
        Assignment.start_reason,
        Assignment.last_seq,
        Assignment.last_progress_hash,
        Assignment.daemon_state,
        Assignment.wait_reason,
        Assignment.result_seq,
        Assignment.result_hash,
        Assignment.result,
        Assignment.closed_at,
        Assignment.closed_by,
        Launch.id.label('launch_id'),
        Launch.started_at,
        Launch.cli_version,
        Launch.exit_state.label('launch_exit_state'),
        Run.status.label('run_status'),
        Run.requester_id,
        Round.id.label('round_id'),
        Round.project_id,
        Stop.run_id.label('stop_run_id'),
        Stop.actor_id.label('stop_actor_id'),
        Stop.reason.label('stop_reason'),
        Stop.received_at.label('stop_received_at'),
        Closure.cause.label('run_cause'),
    )


def offer_query(
    *columns: InstrumentedAttribute | Label, owner_id: UUID, generation: int, job_id: UUID, run_id: UUID, no: int
) -> Select:
    """``columns`` of one TC run offered to this generation of the owner's PC, with its job, run and round."""
    query = (
        select(*columns)
        .select_from(Job)
        .join(Assignment, Assignment.job_id == Job.id)
        .outerjoin(Launch, (Launch.job_id == Assignment.job_id) & (Launch.assignment_no == Assignment.no))
        .join(Run, Run.id == Job.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .outerjoin(Stop, Stop.run_id == Run.id)
        .outerjoin(Closure, Closure.run_id == Run.id)
        .where(
            Job.owner_id == owner_id,
            Job.id == job_id,
            Job.run_id == run_id,
            Job.role == 'tc',
            Assignment.generation == generation,
        )
    )
    if no > _LAST_ASSIGNMENT_NO:
        return query.where(false())
    return query.where(Assignment.no == no)


async def offer(db: AsyncSession, owner_id: UUID, generation: int, job_id: UUID, run_id: UUID, no: int) -> Row | None:
    """One TC run offered to this generation of the owner's PC, open or closed, with its run and round."""
    query = offer_query(
        *_offer_columns(),
        owner_id=owner_id,
        generation=generation,
        job_id=job_id,
        run_id=run_id,
        no=no,
    )
    return (await db.execute(query)).one_or_none()


async def offers(
    db: AsyncSession, owner_id: UUID, generation: int, keys: Sequence[tuple[UUID, UUID, int]]
) -> Sequence[Row]:
    """The offers these keys name for this owner's PC in one query, in queue order."""
    pairs = [(job_id, run_id, no) for job_id, run_id, no in keys if 0 <= no <= _LAST_ASSIGNMENT_NO]
    if not pairs:
        return []
    query = (
        select(*_offer_columns())
        .select_from(Job)
        .join(Assignment, Assignment.job_id == Job.id)
        .outerjoin(Launch, (Launch.job_id == Assignment.job_id) & (Launch.assignment_no == Assignment.no))
        .join(Run, Run.id == Job.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .outerjoin(Stop, Stop.run_id == Run.id)
        .outerjoin(Closure, Closure.run_id == Run.id)
        .where(
            Job.owner_id == owner_id,
            Job.role == 'tc',
            Assignment.generation == generation,
            tuple_(Job.id, Job.run_id, Assignment.no).in_(pairs),
        )
        .order_by(Job.queue_no)
    )
    return (await db.execute(query)).all()


async def record_exit_state(db: AsyncSession, launch_id: UUID, *, state: str, confirmed_at: datetime | None) -> None:
    await db.execute(
        update(Launch).where(Launch.id == launch_id).values(exit_state=state, exit_confirmed_at=confirmed_at)
    )


async def open_offers(db: AsyncSession, owner_id: UUID, generation: int) -> Sequence[Row[UUID, UUID, int, str | None]]:
    """Every offer this generation of the PC holds open, in queue order."""
    return (
        await db.execute(
            select(Job.id, Job.run_id, Assignment.no, Assignment.start_decision)
            .join(Assignment, Assignment.job_id == Job.id)
            .where(Job.owner_id == owner_id, Assignment.generation == generation, Assignment.closed_at.is_(None))
            .order_by(Job.queue_no)
        )
    ).all()


async def record_decision(
    db: AsyncSession, job_id: UUID, no: int, *, request_id: str, decision: str, reason: str | None
) -> None:
    await db.execute(
        update(Assignment)
        .where(Assignment.job_id == job_id, Assignment.no == no)
        # What the PC reported before the decision keeps its sequence, and says nothing about work after it.
        .values(start_request_id=request_id, start_decision=decision, start_reason=reason, daemon_state=None)
    )


async def record_progress(
    db: AsyncSession, job_id: UUID, no: int, *, seq: int, digest: bytes, state: str, wait_reason: str | None
) -> None:
    await db.execute(
        update(Assignment)
        .where(Assignment.job_id == job_id, Assignment.no == no)
        .values(last_seq=seq, last_progress_hash=digest, daemon_state=state, wait_reason=wait_reason)
    )


async def record_started(db: AsyncSession, launch_id: UUID, started_at: datetime) -> None:
    await db.execute(update(Launch).where(Launch.id == launch_id).values(started_at=started_at))


async def record_result(
    db: AsyncSession, job_id: UUID, no: int, *, seq: int, digest: bytes, result: dict[str, object], at: datetime
) -> None:
    await db.execute(
        update(Assignment)
        .where(Assignment.job_id == job_id, Assignment.no == no)
        .values(result_seq=seq, result_hash=digest, result=result, result_at=at)
    )


async def insert_launch(db: AsyncSession, launch: Launch) -> None:
    db.add(launch)
    await db.flush()


async def start_run(db: AsyncSession, run_id: UUID) -> int:
    version = await db.scalar(
        update(Run).where(Run.id == run_id).values(status='running', version=Run.version + 1).returning(Run.version)
    )
    assert version is not None
    return version


async def abort_run(
    db: AsyncSession,
    run_id: UUID,
    *,
    cause: str,
    now: datetime,
    actor_id: UUID | None = None,
    reason: str | None = None,
    preserved_count: int | None = None,
    retry_open_at: datetime | None = None,
) -> int:
    """End the run without a verdict, record why, and return its new version."""
    version = await db.scalar(
        update(Run)
        .where(Run.id == run_id)
        .values(status='aborted', ended_at=now, version=Run.version + 1)
        .returning(Run.version)
    )
    assert version is not None
    db.add(
        Closure(
            run_id=run_id,
            at=now,
            cause=cause,
            actor_id=actor_id,
            reason=reason,
            preserved_count=preserved_count,
            retry_open_at=retry_open_at,
        )
    )
    await db.flush()
    return version


async def kept_offers(
    db: AsyncSession, owner_id: UUID, *, before: int
) -> Sequence[Row[UUID, int, UUID, str, UUID, UUID]]:
    """Open offers of earlier generations of the PC that are not waiting to be handed over.

    They are those allowed to start, and those refused whose end the PC never reported.
    """
    return (
        await db.execute(
            select(
                Job.id,
                Assignment.no,
                Job.run_id,
                Run.status.label('run_status'),
                Round.id.label('round_id'),
                Round.project_id,
            )
            .join(Assignment, Assignment.job_id == Job.id)
            .join(Run, Run.id == Job.run_id)
            .join(RoundCase, RoundCase.id == Run.case_id)
            .join(Round, Round.id == RoundCase.round_id)
            .where(
                Job.owner_id == owner_id,
                Job.role == 'tc',
                Assignment.generation < before,
                Job.state != 'assigned',
                Assignment.closed_at.is_(None),
            )
            .order_by(Job.run_id)
        )
    ).all()


async def ended_counts(db: AsyncSession, owner_id: UUID, cause: str) -> dict[int, int]:
    """How many of the owner's started runs ended for ``cause``, by the generation of the PC that ran them."""
    rows = await db.execute(
        select(Assignment.generation, func.count().label('ended'))
        .join(Launch, (Launch.job_id == Assignment.job_id) & (Launch.assignment_no == Assignment.no))
        .join(Job, Job.id == Assignment.job_id)
        .join(Closure, Closure.run_id == Job.run_id)
        .where(Job.owner_id == owner_id, Job.role == 'tc', Closure.cause == cause)
        .group_by(Assignment.generation)
    )
    return {row.generation: row.ended for row in rows}
