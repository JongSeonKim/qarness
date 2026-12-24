from typing import TYPE_CHECKING

from sqlalchemy import func, select

from backend.app.execution.model.rounds import RoundCase
from backend.app.execution.model.runs import Job, Run, RunProfile, RunStep, Snapshot

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def lock_case(db: AsyncSession, project_id: UUID, round_id: UUID, tc_id: UUID) -> UUID | None:
    return await db.scalar(
        select(RoundCase.id)
        .where(RoundCase.project_id == project_id, RoundCase.round_id == round_id, RoundCase.tc_id == tc_id)
        .with_for_update(key_share=True)
    )


async def lock_latest_run(db: AsyncSession, case_id: UUID) -> Run | None:
    return await db.scalar(
        select(Run).where(Run.case_id == case_id).order_by(Run.attempt.desc()).limit(1).with_for_update(key_share=True)
    )


async def find_snapshot(db: AsyncSession, case_id: UUID) -> Snapshot | None:
    return await db.scalar(select(Snapshot).where(Snapshot.case_id == case_id))


async def insert_snapshot(db: AsyncSession, row: Snapshot) -> None:
    db.add(row)
    await db.flush()


async def next_queue_no(db: AsyncSession, owner_id: UUID) -> int:
    return (await db.scalar(select(func.max(Job.queue_no)).where(Job.owner_id == owner_id)) or 0) + 1


async def insert_run(db: AsyncSession, run: Run, steps: list[RunStep], profiles: list[RunProfile], job: Job) -> None:
    db.add(run)
    await db.flush()
    db.add_all(steps)
    db.add_all(profiles)
    db.add(job)
    await db.flush()


async def round_runs(db: AsyncSession, round_id: UUID) -> list[tuple[UUID, UUID, int, str]]:
    rows = await db.execute(
        select(RoundCase.tc_id, Run.id, Run.attempt, Run.status)
        .join(Run, Run.case_id == RoundCase.id)
        .where(RoundCase.round_id == round_id)
        .order_by(Run.attempt)
    )
    return [(tc_id, run_id, attempt, status) for tc_id, run_id, attempt, status in rows]


async def waiting_count(db: AsyncSession, requester_id: UUID) -> int:
    query = select(func.count()).select_from(Run).where(Run.requester_id == requester_id, Run.status == 'waiting')
    return await db.scalar(query) or 0


async def running_count(db: AsyncSession, requester_id: UUID) -> int:
    query = select(func.count()).select_from(Run).where(Run.requester_id == requester_id, Run.status == 'running')
    return await db.scalar(query) or 0


async def unfinished_uses(db: AsyncSession, owner_id: UUID, provider: str, roles: tuple[str, ...]) -> bool:
    """Whether a run that has not ended froze a profile of this provider for one of these roles."""
    found = await db.scalar(
        select(Run.id)
        .join(RunProfile, RunProfile.run_id == Run.id)
        .where(
            Run.status.in_(('waiting', 'running')),
            RunProfile.owner_id == owner_id,
            RunProfile.role.in_(roles),
            RunProfile.snapshot['provider'].astext == provider,
        )
        .limit(1)
    )
    return found is not None
