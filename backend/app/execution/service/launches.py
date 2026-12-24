"""Allow an offered job to start once, take what the PC reports of it, and end runs whose PC was replaced.

The caller holds the requester's account, daemon owner and registration locks. An offer is found without further locks;
its round is then locked and the offer is read again, so that everything is judged by what was committed while the lock
was waited for. A progress report shares the round lock; whatever may end a run locks the round against other writers.
The run, the job and the offer are written after that, and the stream head is last and is the caller's.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from backend.app.execution.crud import actions as actions_crud
from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.domain import actions as action_rules
from backend.app.execution.domain import evidence
from backend.app.execution.domain import launch as rules
from backend.app.execution.domain.runs import OPEN_STATUSES
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.service import results, rounds
from backend.app.execution.service.dispatch import RunChange

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.domain.launch import StartOutcome as StartOutcome
    from backend.database import AsyncSession

type ReportOutcome = Literal['accepted', 'invalid_request', 'stale_dispatch', 'result_conflict']
type ProgressOutcome = Literal['accepted', 'stale_dispatch', 'conflict']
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


# What a PC reports of work it was allowed to start, as opposed to work it still waits to start.
_AFTER_START = frozenset({'starting', 'running', 'stopping'})


@dataclass(frozen=True, slots=True)
class ProgressReport:
    """Where the PC says an offer is."""

    seq: int
    digest: bytes
    state: str
    started_at: datetime | None
    wait_reason: str | None


@dataclass(frozen=True, slots=True)
class EndReport:
    """What the PC said when it ended an offer, and the whole message as it sent it."""

    role: str
    producer: str
    state: str
    termination: str
    reason: str | None
    seq: int
    digest: bytes
    body: dict[str, object]
    started_at: datetime | None
    # Only a model the CLI itself reported.
    observed_model: str | None
    applied_config_version: str | None
    # None when it is not an execution result in the agreed form.
    output: results.Output | None


@dataclass(frozen=True, slots=True)
class Held:
    """What the server recorded for an offer the PC holds."""

    key: Key
    start_request_id: str | None
    start_decision: StartDecision
    accepted_result_seq: int | None
    cancel_requested: bool
    resolved: bool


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


async def bump_rounds(
    db: AsyncSession, owner_id: UUID, found: Collection[tuple[UUID, UUID]], now: datetime
) -> list[RoundChange]:
    """Raise the version of each round once, in ID order; ``found`` holds round and project IDs."""
    changes: list[RoundChange] = []
    for round_id, project_id in sorted(set(found)):
        row = await rounds.lock_for_request(db, project_id, round_id, changes_round=True)
        await rounds.update_round(db, project_id, row, owner_id, now)
        changes.append(RoundChange(project_id, round_id, row.version + 1))
    return changes


async def _end_runs(
    db: AsyncSession,
    owner_id: UUID,
    ended: Sequence[_Ended],
    *,
    cause: str,
    now: datetime,
    actor_id: UUID | None = None,
    reason: str | None = None,
) -> Changes:
    """Abort runs on behalf of the PC or the server, under the locks of their rounds."""
    runs: list[RunChange] = []
    for item in ended:
        version = await launches_crud.abort_run(db, item.run_id, cause=cause, now=now, actor_id=actor_id, reason=reason)
        await dispatch_crud.set_job(db, item.job_id, state='terminal', wait_reason=None)
        runs.append(RunChange(item.project_id, item.run_id, version))
    return Changes(await bump_rounds(db, owner_id, [(item.round_id, item.project_id) for item in ended], now), runs)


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
    cli_versions: Mapping[str, str],
    now: datetime,
) -> tuple[StartOutcome, Changes]:
    """Decide one request to start and record the first decision of the offer.

    ``permitted`` is whether the requester may still run QA work, and ``projects`` where. ``cli_versions`` is what the
    PC last reported of each provider's CLI.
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
            cancel_requested=found.stop_run_id is not None or found.run_cause == 'waiting_cancelled',
            previous=previous,
            reported=found.result_hash is not None or found.daemon_state in _AFTER_START,
            capable=capable,
            permitted=permitted
            and (projects is None or found.project_id in projects)
            and round_row.phase != 'finalized'
            and not round_row.account_targets,
        )
    )
    if outcome in ('stale_dispatch', 'spec_conflict', 'canceled') or previous is not None:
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
    if not granted:
        # The offer stays open so that the same request is refused the same way and the PC can report its end.
        await dispatch_crud.release_occupancy(db, found.job_id, found.no, now)
        ended = _Ended(found.job_id, found.run_id, found.round_id, found.project_id)
        # A PC that lacks the capability has to be updated, which the run calls a start it rejected.
        cause = 'start_rejected' if outcome == 'capability_missing' else outcome
        return outcome, await _end_runs(db, owner_id, [ended], cause=cause, now=now)

    await launches_crud.insert_launch(
        db,
        dispatch_model.Launch(
            id=uuid4(),
            job_id=found.job_id,
            assignment_no=found.no,
            approved_at=now,
            cli_version=cli_versions.get(found.provider),
        ),
    )
    await dispatch_crud.set_job(db, found.job_id, state='start_granted', wait_reason=None)
    version = await launches_crud.start_run(db, found.run_id)
    rounds_changed = await bump_rounds(db, owner_id, [(found.round_id, found.project_id)], now)
    return outcome, Changes(rounds_changed, [RunChange(found.project_id, found.run_id, version)])


async def report_progress(
    db: AsyncSession, owner_id: UUID, generation: int, key: Key, report: ProgressReport, *, now: datetime
) -> tuple[ProgressOutcome, Changes]:
    """Apply a progress report newer than the last one; the start of work is noted from it.

    What arrives late, after the end report or for a finalized round is taken and changes nothing.
    """
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    if found is None:
        return 'stale_dispatch', Changes()
    round_row = await rounds.lock_for_request(db, found.project_id, found.round_id, changes_round=False)
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    assert found is not None  # Offers are closed but never removed.
    if found.result_hash is not None:
        return 'accepted', Changes()
    if found.closed_at is not None:
        return 'stale_dispatch', Changes()
    if found.last_seq is not None and report.seq <= found.last_seq:
        other = report.seq == found.last_seq and report.digest != found.last_progress_hash
        return ('conflict' if other else 'accepted'), Changes()
    if round_row.phase == 'finalized':
        return 'accepted', Changes()

    await launches_crud.record_progress(
        db,
        found.job_id,
        found.no,
        seq=report.seq,
        digest=report.digest,
        state=report.state,
        wait_reason=report.wait_reason,
    )
    stop_received = False
    if (
        report.state == 'stopping'
        and found.stop_run_id is not None
        and found.stop_received_at is None
        and found.run_status in OPEN_STATUSES
    ):
        stop_received = await actions_crud.record_stop_received(db, found.run_id, now)
    started = found.launch_id is not None and found.started_at is None and report.started_at is not None
    if started:
        await launches_crud.record_started(db, found.launch_id, report.started_at)
        await dispatch_crud.set_job(db, found.job_id, state='running', wait_reason=None)
    shown = started or report.wait_reason != found.wait_reason
    if (not shown and not stop_received) or found.run_status not in OPEN_STATUSES:
        return 'accepted', Changes()
    version = await dispatch_crud.bump_run(db, found.run_id)
    return 'accepted', Changes(runs=[RunChange(found.project_id, found.run_id, version)])


async def take_end(
    db: AsyncSession, owner_id: UUID, generation: int, key: Key, report: EndReport, *, now: datetime
) -> tuple[ReportOutcome, Changes, results.Judged | None]:
    """Take the one end report of an offer, and say what verdict it recorded.

    A report that the end is unknown is not received, so the slot stays held. A run that had already ended keeps its
    cause, and a finalized round its runs: then the report only closes the offer and frees the slot.
    """
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    if found is None:
        return 'stale_dispatch', Changes(), None
    # Every offer found here runs a TC, so a report of a review does not fit it.
    if report.role != 'exec':
        return 'invalid_request', Changes(), None
    round_row = await rounds.lock_for_request(db, found.project_id, found.round_id, changes_round=True)
    # Judged only now: the server may have closed the offer while the lock was waited for.
    found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
    assert found is not None  # Offers are closed but never removed.
    if found.result_hash is not None:
        outcome = _stored_result_outcome(closed_by=found.closed_by, stored_hash=found.result_hash, digest=report.digest)
        return outcome, Changes(), None
    ran = report.termination == 'confirmed' and found.launch_id is not None
    if found.closed_at is not None or not (ran or report.termination == 'not_started'):
        return 'stale_dispatch', Changes(), None

    await launches_crud.record_result(
        db,
        found.job_id,
        found.no,
        seq=report.seq,
        digest=report.digest,
        result=evidence.mask_body(report.body),
        at=now,
    )
    if found.stop_run_id is not None and found.stop_received_at is None:
        await actions_crud.record_stop_received(db, found.run_id, now)
    await dispatch_crud.set_job(db, found.job_id, state='terminal', wait_reason=None)
    if found.run_status not in OPEN_STATUSES or round_row.phase == 'finalized':
        await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
        return 'accepted', Changes(), None
    if not ran:
        await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
        ended = _Ended(found.job_id, found.run_id, found.round_id, found.project_id)
        stopped = found.stop_run_id is not None
        cause = 'human_stop' if stopped else rules.abort_cause(report.state, report.reason)
        return (
            'accepted',
            await _end_runs(
                db,
                owner_id,
                [ended],
                cause=cause,
                now=now,
                actor_id=found.stop_actor_id if stopped else None,
                reason=found.stop_reason if stopped else None,
            ),
            None,
        )

    if found.started_at is None and report.started_at is not None:
        await launches_crud.record_started(db, found.launch_id, report.started_at)
    taken = await results.take(
        db,
        results.Ran(
            job_id=found.job_id,
            assignment_no=found.no,
            run_id=found.run_id,
            requester_id=found.requester_id,
            launch_id=found.launch_id,
            cli_version=found.cli_version,
            profile_id=found.profile_id,
            requested_model=found.requested_model,
            stop_requested=found.stop_run_id is not None,
            stop_actor_id=found.stop_actor_id,
            stop_reason=found.stop_reason,
        ),
        results.Report(
            producer=report.producer,
            state=report.state,
            reason=report.reason,
            observed_model=report.observed_model,
            applied_config_version=report.applied_config_version,
            output=report.output,
        ),
        now=now,
    )
    runs = [RunChange(found.project_id, found.run_id, taken.run_version)]
    if not taken.ended:
        # The PC's process is over, so its slot is free while the files follow on the open offer.
        await dispatch_crud.release_occupancy(db, found.job_id, found.no, now)
        return 'accepted', Changes(runs=runs), None
    await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
    changed = await bump_rounds(db, owner_id, [(found.round_id, found.project_id)], now)
    return 'accepted', Changes(changed, runs), taken.judged


def _stored_result_outcome(*, closed_by: str | None, stored_hash: bytes, digest: bytes) -> ReportOutcome:
    answer = action_rules.closed_result_answer(closed_by=closed_by or 'result', stored=True, same=stored_hash == digest)
    if answer == 'same_response':
        return 'accepted'
    return 'stale_dispatch' if answer == 'stale_dispatch' else 'result_conflict'


async def reconcile(
    db: AsyncSession,
    owner_id: UUID,
    generation: int,
    keys: Sequence[Key],
    *,
    held_ids: Collection[str],
    now: datetime,
) -> list[Held]:
    """What was recorded for the offers the PC holds; offers it was never made or that were withdrawn are left out."""
    held: list[Held] = []
    for key in keys:
        found = await launches_crud.offer(db, owner_id, generation, key.job_id, key.attempt_id, key.assignment_no)
        if found is None:
            continue
        closure = (
            'open'
            if found.closed_at is None
            else ('closed_by_server' if found.closed_by == 'server' else 'closed_by_result')
        )
        if closure == 'closed_by_result' and found.result_hash is None:
            continue
        decision = cast('StartDecision', found.start_decision or 'not_seen')
        cancelled, resolved = action_rules.reconcile_answer(
            closure,
            stop_requested=found.stop_run_id is not None,
            waiting_cancelled=found.run_cause == 'waiting_cancelled',
        )
        held.append(Held(key, found.start_request_id, decision, found.result_seq, cancelled, resolved))
    for row in await actions_crud.cancelled_offers(db, owner_id, generation):
        if str(row.job_id) in held_ids:
            continue
        await dispatch_crud.close_assignment(db, row.job_id, row.no, now, closed_by='server')
    return held


async def missing(db: AsyncSession, owner_id: UUID, generation: int, *, held: Collection[str]) -> list[Missing]:
    return [
        Missing(Key(job_id, run_id, no), cast('StartDecision', decision or 'not_seen'))
        for job_id, run_id, no, decision in await launches_crud.open_offers(db, owner_id, generation)
        if str(job_id) not in held
    ]


async def end_replaced(db: AsyncSession, owner_id: UUID, *, before: int, now: datetime) -> Changes:
    """Abort the unjudged runs that earlier generations of the PC were allowed to start.

    Every round a replacement writes to is locked here in one ID-ordered pass: those with a run to end against other
    writers, and those that only have offers closed or work handed over with a shared lock. Which runs to end is read
    again under the locks.
    """
    kept = await launches_crud.kept_offers(db, owner_id, before=before)
    changing = {row.round_id: row.project_id for row in kept if row.run_status == 'running'}
    offered = {row.round_id for row in await dispatch_crud.open_offers(db, owner_id, before=before)}
    for round_id in sorted(offered | {row.round_id for row in kept}):
        if round_id in changing:
            await rounds.lock_for_request(db, changing[round_id], round_id, changes_round=True)
        else:
            await dispatch_crud.lock_rounds(db, [round_id])
    ended = [
        _Ended(row.id, row.run_id, row.round_id, row.project_id)
        for row in await launches_crud.kept_offers(db, owner_id, before=before)
        if row.run_status == 'running'
    ]
    return await _end_runs(db, owner_id, ended, cause='device_replaced', now=now)


async def release_replaced(db: AsyncSession, owner_id: UUID, *, before: int, now: datetime) -> None:
    """Close the offers earlier generations of the PC can no longer report on, and free the slots still held."""
    for row in await launches_crud.kept_offers(db, owner_id, before=before):
        await dispatch_crud.close_assignment(db, row.id, row.no, now, closed_by='server')


async def replaced_counts(db: AsyncSession, owner_id: UUID) -> dict[int, int]:
    return await launches_crud.ended_counts(db, owner_id, 'device_replaced')
