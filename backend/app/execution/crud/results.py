from typing import TYPE_CHECKING

from sqlalchemy import select, update

from backend.app.execution.model.runs import Run, RunStep

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.model.results import Artifact, ModelObservation, Seal
    from backend.database import AsyncSession


async def step_criteria(db: AsyncSession, run_id: UUID) -> dict[str, int]:
    """The evidence criteria revision of every step of the run."""
    query = select(RunStep.step_id, RunStep.criteria_version).where(RunStep.run_id == run_id)
    return {row.step_id: row.criteria_version for row in await db.execute(query)}


async def set_step_result(db: AsyncSession, run_id: UUID, step_id: str, result: dict[str, object]) -> None:
    await db.execute(update(RunStep).where(RunStep.run_id == run_id, RunStep.step_id == step_id).values(result=result))


async def insert_observation(db: AsyncSession, observation: ModelObservation) -> None:
    db.add(observation)
    await db.flush()


async def insert_artifacts(db: AsyncSession, artifacts: list[Artifact]) -> None:
    db.add_all(artifacts)
    await db.flush()


async def insert_seal(db: AsyncSession, seal: Seal) -> None:
    db.add(seal)
    await db.flush()


async def record_verdict(db: AsyncSession, run_id: UUID, *, verdict: str, reason: str, now: datetime) -> int:
    version = await db.scalar(
        update(Run)
        .where(Run.id == run_id)
        .values(status='recorded', verdict=verdict, reason=reason, ended_at=now, version=Run.version + 1)
        .returning(Run.version)
    )
    assert version is not None
    return version
