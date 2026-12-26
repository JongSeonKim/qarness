from typing import TYPE_CHECKING

from sqlalchemy import and_, func, or_, select, text

from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.domain.results import FILES_PENDING
from backend.app.execution.model.dispatch import Assignment, Launch
from backend.app.execution.model.results import Artifact, Evidence
from backend.app.execution.model.rounds import Round, RoundCase
from backend.app.execution.model.runs import Job, Run, Stop

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Row

    from backend.database import AsyncSession

# Select offer columns so a reread after locking bypasses SQLAlchemy's identity map.


async def offer(db: AsyncSession, owner_id: UUID, generation: int, job_id: UUID, run_id: UUID, no: int) -> Row | None:
    query = launches_crud.offer_query(
        Job.id.label('job_id'),
        Job.spec,
        Assignment.no,
        Assignment.profile_id,
        Assignment.requested_model,
        Assignment.closed_at,
        Assignment.closed_by,
        Assignment.result_hash,
        Assignment.result,
        Launch.id.label('launch_id'),
        Launch.cli_version,
        Run.id.label('run_id'),
        Run.case_id,
        Run.requester_id,
        Round.id.label('round_id'),
        Round.project_id,
        Stop.run_id.label('stop_run_id'),
        Stop.actor_id.label('stop_actor_id'),
        Stop.reason.label('stop_reason'),
        owner_id=owner_id,
        generation=generation,
        job_id=job_id,
        run_id=run_id,
        no=no,
    )
    return (await db.execute(query)).one_or_none()


async def open_assignment(
    db: AsyncSession, owner_id: UUID, generation: int, job_id: UUID, attempt_id: UUID, no: int
) -> Row | None:
    query = (
        select(
            Job.role,
            Job.spec,
            Job.run_id,
            Job.review_attempt_id,
            Round.id.label('round_id'),
            Round.project_id,
        )
        .select_from(Job)
        .join(Assignment, Assignment.job_id == Job.id)
        .join(Run, Run.id == Job.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .where(
            Job.id == job_id,
            Job.owner_id == owner_id,
            Assignment.no == no,
            Assignment.generation == generation,
            Assignment.closed_at.is_(None),
            # A review is named by its attempt, an execution by its run.
            or_(
                and_(Job.role == 'tc', Job.run_id == attempt_id),
                and_(Job.role == 'review', Job.review_attempt_id == attempt_id),
            ),
        )
    )
    return (await db.execute(query)).one_or_none()


async def registered_evidence(db: AsyncSession, run_id: UUID, artifact_id: str) -> Row | None:
    query = select(Evidence.id, Evidence.object_key, Evidence.bytes, Evidence.sha256).where(
        Evidence.run_id == run_id, Evidence.artifact_id == artifact_id
    )
    return (await db.execute(query)).one_or_none()


async def artifact(
    db: AsyncSession, job_id: UUID, assignment_no: int, artifact_id: str, *, lock: bool = False
) -> Artifact | None:
    query = select(Artifact).where(
        Artifact.job_id == job_id,
        Artifact.assignment_no == assignment_no,
        Artifact.artifact_id == artifact_id,
    )
    return await db.scalar(query.with_for_update() if lock else query)


async def artifacts(db: AsyncSession, job_id: UUID, assignment_no: int) -> Sequence[Artifact]:
    query = select(Artifact).where(Artifact.job_id == job_id, Artifact.assignment_no == assignment_no)
    return list(await db.scalars(query))


async def pending_count(db: AsyncSession, job_id: UUID, assignment_no: int) -> int:
    query = (
        select(func.count())
        .select_from(Artifact)
        .where(
            Artifact.job_id == job_id,
            Artifact.assignment_no == assignment_no,
            Artifact.state.in_(FILES_PENDING),
        )
    )
    return await db.scalar(query) or 0


async def count_evidence(db: AsyncSession, run_id: UUID) -> int:
    return await db.scalar(select(func.count()).select_from(Evidence).where(Evidence.run_id == run_id)) or 0


async def evidence_usage(db: AsyncSession) -> tuple[int, datetime | None]:
    total, latest = (await db.execute(select(func.sum(Evidence.bytes), func.max(Evidence.registered_at)))).one()
    return int(total or 0), latest


async def evidence_for_run(db: AsyncSession, run_id: UUID) -> dict[str, Evidence]:
    rows = await db.scalars(select(Evidence).where(Evidence.run_id == run_id))
    return {row.artifact_id: row for row in rows}


async def evidence_key(db: AsyncSession, evidence_id: UUID) -> str | None:
    return await db.scalar(select(Evidence.object_key).where(Evidence.id == evidence_id))


async def evidence_original(db: AsyncSession, run_id: UUID, evidence_id: UUID) -> Row | None:
    query = (
        select(
            Evidence.artifact_id,
            Evidence.object_key,
            Evidence.bytes,
            Evidence.sha256,
            Round.project_id,
            Job.spec,
        )
        .select_from(Evidence)
        .join(Run, Run.id == Evidence.run_id)
        .join(RoundCase, RoundCase.id == Run.case_id)
        .join(Round, Round.id == RoundCase.round_id)
        .join(Job, and_(Job.run_id == Run.id, Job.role == 'tc'))
        .where(Evidence.run_id == run_id, Evidence.id == evidence_id)
    )
    return (await db.execute(query)).one_or_none()


async def insert_evidence(db: AsyncSession, row: Evidence) -> None:
    db.add(row)
    await db.flush()


async def set_lock_timeout_ms(db: AsyncSession, timeout_ms: int) -> None:
    await db.execute(text(f"SET LOCAL lock_timeout = '{int(timeout_ms)}ms'"))
