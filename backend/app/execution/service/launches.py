"""Allow an offered job to start once, and end runs that never started or whose PC was replaced.

The caller holds the requester's account, daemon owner and registration locks. An offer is found without further locks;
its round is then locked against other writers and the offer is read again. The run, the job and the offer are written
after that, and the stream head is last and is the caller's.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.domain import launch as rules
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.service import rounds
from backend.app.execution.service.dispatch import RunChange

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.domain.launch import StartOutcome as StartOutcome
    from backend.database import AsyncSession

type ReportOutcome = Literal['accepted', 'stale_dispatch', 'result_conflict']
type StartDecision = Literal['not_seen', 'granted', 'denied']


@dataclass(frozen=True, slots=True)
class Key:
    """How the PC names one offer."""

    job_id: UUID
    attempt_id: UUID
    assignment_no: int


@dataclass(frozen=True, slots=True)
class RoundChange:
    """A round with a run whose status changed."""

    project_id: UUID
    round_id: UUID
    version: int


@dataclass(frozen=True, slots=True)
class Changes:
    rounds: list[RoundChange] = field(default_factory=list)
    runs: list[RunChange] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class EndReport:
    """What the PC said when it ended an offer, and the whole message as it sent it."""

    state: str
    termination: str
    reason: str | None
    seq: int
    digest: bytes
    body: dict[str, object]


@dataclass(frozen=True, slots=True)
class Held:
    """What the server recorded for an offer the PC holds."""

    key: Key
    start_request_id: str | None
    start_decision: StartDecision
    accepted_result_seq: int | None


@dataclass(frozen=True, slots=True)
class Missing:
    """An open offer the PC does not say it holds."""

    key: Key
    start_decision: StartDecision


@dataclass(frozen=True, slots=True)
class _Ended:
    job_id: UUID
    run_id: UUID
    round_id: UUID
    project_id: UUID


async def _bump_rounds(
    db: AsyncSession, owner_id: UUID, found: Collection[tuple[UUID, UUID]], now: datetime
) -> list[RoundChange]:
    """Raise the version of each round once, in ID order; ``found`` holds round and project IDs."""
    changes: list[RoundChange] = []
    for round_id, project_id in sorted(set(found)):
        row = await rounds.lock_for_request(db, project_id, round_id, changes_round=True)
        await rounds.update_round(db, project_id, row, owner_id, now)
        changes.append(RoundChange(project_id, round_id, row.version + 1))
    return changes


async def _end_runs(db: AsyncSession, owner_id: UUID, ended: Sequence[_Ended], *, cause: str, now: datetime) -> Changes:
    """Abort runs on behalf of the PC or the server, under the locks of their rounds."""
    runs: list[RunChange] = []
    for item in ended:
        version = await launches_crud.end_run(db, item.run_id, now)
        await launches_crud.insert_closure(db, run_model.Closure(run_id=item.run_id, at=now, cause=cause))
        await dispatch_crud.set_job(db, item.job_id, state='terminal', wait_reason=None)
        runs.append(RunChange(item.project_id, item.run_id, version))
    return Changes(await _bump_rounds(db, owner_id, [(item.round_id, item.project_id) for item in ended], now), runs)


async def start(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    key: Key,
    *,
    request_id: str,
    fingerprint: str,
    capable: bool,
    permitted: bool,
    projects: Sequence[UUID] | None,
    now: datetime,
) -> tuple[StartOutcome, Changes]:
    """Decide one request to start and record the first decision of the offer.

    ``permitted`` is whether the requester may still run QA work, and ``projects`` where.
    """
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    if found is None:
        return 'stale_dispatch', Changes()
    round_row = await rounds.lock_for_request(db, found.project_id, found.round_id, changes_round=True)
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    assert found is not None  # Offers are closed but never removed.

    previous = None
    if found.start_decision is not None:
        previous = rules.Decision(found.start_request_id, cast('rules.Denial | None', found.start_reason))
    outcome = rules.judge_start(
        rules.StartRequest(
            request_id=request_id,
            current=found.closed_at is None,
            same_specification=found.spec_fingerprint == fingerprint,
            run_ended=found.run_status != 'waiting',
            previous=previous,
            capable=capable,
            permitted=permitted
            and (projects is None or found.project_id in projects)
            and round_row.phase != 'finalized'
            and not round_row.account_targets,
        )
    )
    # A missing capability is answered without a record: the contract names no cause to end the run with.
    if outcome in ('stale_dispatch', 'spec_conflict', 'capability_missing') or previous is not None:
        return outcome, Changes()

    granted = outcome == 'granted'
    await launches_crud.record_decision(
        db,
        found.job_id,
        found.no,
        request_id=request_id,
        decision='granted' if granted else 'denied',
        reason=None if granted else outcome,
    )
    if outcome == 'canceled':
        return outcome, Changes()
    if not granted:
        # The offer stays open so that the same request is refused the same way and the PC can report its end.
        await launches_crud.release_occupancy(db, found.job_id, found.no, now)
        ended = _Ended(found.job_id, found.run_id, found.round_id, found.project_id)
        return outcome, await _end_runs(db, owner_id, [ended], cause=outcome, now=now)

    await launches_crud.insert_launch(
        db, dispatch_model.Launch(id=uuid4(), job_id=found.job_id, assignment_no=found.no, approved_at=now)
    )
    await dispatch_crud.set_job(db, found.job_id, state='start_granted', wait_reason=None)
    version = await launches_crud.start_run(db, found.run_id)
    rounds_changed = await _bump_rounds(db, owner_id, [(found.round_id, found.project_id)], now)
    return outcome, Changes(rounds_changed, [RunChange(found.project_id, found.run_id, version)])


async def end_unstarted(
    db: AsyncSession, owner_id: UUID, generation: int, key: Key, report: EndReport, *, now: datetime
) -> tuple[ReportOutcome, Changes]:
    """Take the one end report of an offer whose work was never started.

    A report of work that ran, or whose end is unknown, is not received, and neither is one whose cause the contract
    does not name. A run that had already ended only has its offer closed.
    """
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    if found is None:
        return 'stale_dispatch', Changes()
    if found.result_hash is not None:
        return ('accepted' if found.result_hash == report.digest else 'result_conflict'), Changes()
    if report.termination != 'not_started' or found.closed_at is not None:
        return 'stale_dispatch', Changes()
    await rounds.lock_for_request(db, found.project_id, found.round_id, changes_round=True)
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    assert found is not None  # Offers are closed but never removed.

    open_run = found.run_status in ('waiting', 'running')
    cause = None
    if open_run:
        cause = rules.abort_cause(report.state, report.reason, granted=found.start_decision == 'granted')
        if cause is None:
            return 'stale_dispatch', Changes()
    await launches_crud.record_result(
        db, found.job_id, found.no, seq=report.seq, digest=report.digest, result=report.body, at=now
    )
    await dispatch_crud.close_assignment(db, found.job_id, found.no, now)
    await dispatch_crud.set_job(db, found.job_id, state='terminal', wait_reason=None)
    if cause is None:
        return 'accepted', Changes()
    ended = _Ended(found.job_id, found.run_id, found.round_id, found.project_id)
    return 'accepted', await _end_runs(db, owner_id, [ended], cause=cause, now=now)


async def reconcile(db: AsyncSession, owner_id: UUID, generation: int, keys: Sequence[Key]) -> list[Held]:
    """What was recorded for the offers the PC holds; offers it was never made or that were withdrawn are left out."""
    held: list[Held] = []
    for key in keys:
        found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
        if found is None or (found.closed_at is not None and found.result_hash is None):
            continue
        decision = cast('StartDecision', found.start_decision or 'not_seen')
        held.append(Held(key, found.start_request_id, decision, found.result_seq))
    return held


async def missing(db: AsyncSession, owner_id: UUID, generation: int, *, held: Collection[str]) -> list[Missing]:
    return [
        Missing(Key(job_id, run_id, no), cast('StartDecision', decision or 'not_seen'))
        for job_id, run_id, no, decision in await launches_crud.open_offers(db, owner_id, generation)
        if str(job_id) not in held
    ]


async def end_replaced(db: AsyncSession, owner_id: UUID, *, before: int, now: datetime) -> Changes:
    """Abort the unjudged runs that earlier generations of the PC were allowed to start.

    Every round a replacement writes to is locked here in one ID-ordered pass, those that only get unstarted work back
    with a shared lock.
    """
    ended = [
        _Ended(row.id, row.run_id, row.round_id, row.project_id)
        for row in await launches_crud.started(db, owner_id, before=before)
        if row.run_status == 'running'
    ]
    changing = {item.round_id: item.project_id for item in ended}
    offered = {row.round_id for row in await dispatch_crud.open_offers(db, owner_id, before=before)}
    for round_id in sorted(offered | set(changing)):
        if round_id in changing:
            await rounds.lock_for_request(db, changing[round_id], round_id, changes_round=True)
        else:
            await dispatch_crud.lock_rounds(db, [round_id])
    return await _end_runs(db, owner_id, ended, cause='device_replaced', now=now)


async def release_replaced(db: AsyncSession, owner_id: UUID, *, before: int, now: datetime) -> None:
    """Close what earlier generations of the PC were allowed to start and free the slots still held for it."""
    for row in await launches_crud.started(db, owner_id, before=before):
        await dispatch_crud.close_assignment(db, row.id, row.no, now)


async def replaced_counts(db: AsyncSession, owner_id: UUID) -> dict[int, int]:
    return await launches_crud.ended_counts(db, owner_id, 'device_replaced')
