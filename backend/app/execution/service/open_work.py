from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from backend.app.execution.crud import runs as runs_crud
from backend.app.execution.domain import dispatch as dispatch_rules
from backend.app.execution.domain import work as rules

if TYPE_CHECKING:
    from collections.abc import Sequence

    from backend.app.execution.domain.work import Phase
    from backend.database import AsyncSession


type Position = tuple[bool, datetime, UUID]


@dataclass(frozen=True, slots=True)
class Totals:
    running: int
    waiting: int
    reserved: int


@dataclass(frozen=True, slots=True)
class Work:
    job_id: UUID
    run_id: UUID
    attempt_no: int
    project_id: UUID
    round_id: UUID
    round_no: int
    round_name: str | None
    tc_id: UUID
    phase: Phase
    waiting: bool
    since: datetime
    wait_reason: str | None
    provider: str

    @property
    def position(self) -> Position:
        return self.waiting, self.since, self.job_id


async def totals(db: AsyncSession, owner_id: UUID, projects: Sequence[UUID]) -> Totals:
    row = await runs_crud.open_work_totals(db, owner_id, projects)
    return Totals(row.running, row.waiting, row.reserved)


async def read(
    db: AsyncSession,
    owner_id: UUID,
    projects: Sequence[UUID],
    *,
    connection: str,
    after: Position | None,
    limit: int,
) -> list[Work]:
    found: list[Work] = []
    for row in await runs_crud.open_work(db, owner_id, projects, after=after, limit=limit):
        phase = rules.phase(
            run_status=row.status,
            offered=row.state == 'assigned',
            reported=row.daemon_state is not None,
            granted=row.approved_at is not None,
            started=row.started_at is not None,
            stop_requested=row.stop_run_id is not None,
            termination=row.exit_state,
            connection=connection,
        )
        waiting = row.status == 'waiting'
        wait_reason = None
        if waiting:
            wait_reason = dispatch_rules.shown_wait_reason(
                assigned=row.state == 'assigned',
                job_reason=row.wait_reason,
                offer_reason=row.offer_wait_reason,
                connected=connection == 'connected',
            )
        found.append(
            Work(
                job_id=row.job_id,
                run_id=row.run_id,
                attempt_no=row.attempt,
                project_id=row.project_id,
                round_id=row.round_id,
                round_no=row.round_no,
                round_name=row.round_name,
                tc_id=row.tc_id,
                phase=phase,
                waiting=waiting,
                since=row.since,
                wait_reason=wait_reason,
                provider=row.provider,
            )
        )
    return found


async def owners(db: AsyncSession, project_id: UUID, *, tc_id: UUID | None = None) -> Sequence[UUID]:
    return await runs_crud.open_work_owners(db, project_id, tc_id)
