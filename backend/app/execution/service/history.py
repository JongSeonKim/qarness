"""The runs of each TC over every round of a project, the last accepted first.

The caller has checked who may read the project. What a run froze comes from its snapshot and the profile kept when it
was accepted, so editing the TC, a Tool or the profile changes nothing here.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, cast
from uuid import UUID

from backend.app.execution.crud import runs as runs_crud
from backend.app.execution.service import runs

if TYPE_CHECKING:
    from backend.database import AsyncSession

# When a run was accepted and its ID, which is what the runs are ordered and paged by.
type Position = tuple[datetime, UUID]


@dataclass(frozen=True, slots=True)
class Latest:
    """The last accepted run of one TC."""

    tc_id: UUID
    run_id: UUID
    queued_at: datetime


@dataclass(frozen=True, slots=True)
class FrozenTool:
    """A Tool as the run's snapshot holds it."""

    tool_id: UUID
    name: str
    revision: int


@dataclass(frozen=True, slots=True)
class Entry:
    """What the history keeps of one run beyond its attempt."""

    run_id: UUID
    queued_at: datetime
    ended_at: datetime | None
    round_id: UUID
    round_no: int
    round_name: str | None
    tc_revision: int
    tools: tuple[FrozenTool, ...]
    requested_model: str
    observations: tuple[runs.Observation, ...]

    @property
    def position(self) -> Position:
        return self.queued_at, self.run_id


async def latest(db: AsyncSession, project_id: UUID) -> list[Latest]:
    """One run for each TC that was ever run in the project."""
    return [Latest(row.tc_id, row.run_id, row.queued_at) for row in await runs_crud.latest_runs(db, project_id)]


async def read(db: AsyncSession, project_id: UUID, tc_id: UUID, *, after: Position | None, limit: int) -> list[Entry]:
    """The TC's runs after the given one, with two queries however many there are."""
    rows = await runs_crud.case_history(db, project_id, tc_id, after=after, limit=limit)
    observed = await runs.observations(db, [row.job_id for row in rows])
    return [
        Entry(
            run_id=row.run_id,
            queued_at=row.queued_at,
            ended_at=row.ended_at,
            round_id=row.round_id,
            round_no=row.round_no,
            round_name=row.round_name,
            tc_revision=row.tc_revision,
            tools=tuple(
                FrozenTool(cast('UUID', tool['id']), str(tool['name']), cast('int', tool['revision']))
                for tool in row.tools
            ),
            requested_model=row.requested_model,
            # A run still waiting for its files already has what was observed, and shows it once it has ended.
            observations=observed.get(row.job_id, ()) if row.ended_at is not None else (),
        )
        for row in rows
    ]
