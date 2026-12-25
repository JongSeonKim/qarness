"""Allow an offered job to start once, take what the PC reports of it, and end runs whose PC was replaced.

The caller holds the requester's account, daemon owner and registration locks. An offer is found without further locks;
its round is then locked and the offer is read again, so that everything is judged by what was committed while the lock
was waited for. A progress report shares the round lock; whatever may end a run locks the round against other writers.
The run, the job and the offer are written after that, and the stream head is last and is the caller's.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from backend.app.execution.crud import actions as actions_crud
from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.domain import actions as action_rules
from backend.app.execution.domain import evidence
from backend.app.execution.domain import launch as rules
from backend.app.execution.domain import results as result_rules
from backend.app.execution.domain import stop as stop_rules
from backend.app.execution.domain.runs import OPEN_STATUSES
from backend.app.execution.domain.work import WorkChange as WorkChange  # ruff:ignore[typing-only-first-party-import]
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.service import results, rounds
from backend.app.execution.service.dispatch import Ending, RunChange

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
    # How the requester's own open work changed.
    work: set[WorkChange] = field(default_factory=set)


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
    observed_at: datetime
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
    termination_update_accepted: bool = False


@dataclass(frozen=True, slots=True)
class TerminationUpdate:
    """One late confirmation the PC sends in tasks.reconcile."""

    key: Key
    result_seq: int
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class Missing:
    """An open offer the PC does not say it holds."""

    key: Key
    start_decision: StartDecision


@dataclass(frozen=True, slots=True)
class Ended:
    """A run to abort, with its work, round and project."""

    job_id: UUID
    run_id: UUID
    round_id: UUID
    project_id: UUID
    waiting: bool = False
    stop_requested: bool = False
    round_finalized: bool = False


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


async def end_runs(
    db: AsyncSession,
    owner_id: UUID,
    ended: Sequence[Ended],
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
        ending = Ending(owner_id, cause, item.stop_requested, item.round_finalized)
        runs.append(RunChange(item.project_id, item.run_id, version, ended=ending, left_waiting=item.waiting))
    rounds_changed = await bump_rounds(db, owner_id, [(item.round_id, item.project_id) for item in ended], now)
    return Changes(rounds_changed, runs, {'membership'} if ended else set())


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
            cancel_requested=stop_rules.cancel_requested(
                stop_requested=found.stop_run_id is not None,
                waiting_cancelled=found.run_cause == 'waiting_cancelled',
            ),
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
        ended = Ended(
            found.job_id,
            found.run_id,
            found.round_id,
            found.project_id,
            waiting=True,
            round_finalized=round_row.phase == 'finalized',
        )
        # A PC that lacks the capability has to be updated, which the run calls a start it rejected.
        cause = 'start_rejected' if outcome == 'capability_missing' else outcome
        return outcome, await end_runs(db, owner_id, [ended], cause=cause, now=now)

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
    started_run = RunChange(found.project_id, found.run_id, version, left_waiting=True)
    return outcome, Changes(rounds_changed, [started_run], {'state'})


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
    # An offer the server withdrew takes no report, even one it would have accepted unchanged before.
    if _closure(found) == 'closed_by_server':
        return 'stale_dispatch', Changes()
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
    stop_received = await _receive_stop(db, found, report, now=now)
    started = found.launch_id is not None and found.started_at is None and report.started_at is not None
    if started:
        await launches_crud.record_started(db, found.launch_id, report.started_at)
        await dispatch_crud.set_job(db, found.job_id, state='running', wait_reason=None)
    if found.run_status not in OPEN_STATUSES:
        return 'accepted', Changes()
    work = _progress_work(found, report, started=started)
    shown = started or report.wait_reason != found.wait_reason
    if not shown and not stop_received:
        return 'accepted', Changes(work=work)
    version = await dispatch_crud.bump_run(db, found.run_id)
    return 'accepted', Changes(runs=[RunChange(found.project_id, found.run_id, version)], work=work)


async def _receive_stop(db: AsyncSession, found: Any, report: ProgressReport, *, now: datetime) -> bool:
    """Note that the PC has the stop request once it says it is stopping an open run."""
    if (
        report.state != 'stopping'
        or found.stop_run_id is None
        or found.stop_received_at is not None
        or found.run_status not in OPEN_STATUSES
    ):
        return False
    return await actions_crud.record_stop_received(db, found.run_id, now)


def _progress_work(found: Any, report: ProgressReport, *, started: bool) -> set[WorkChange]:
    """What one progress report changes of the open run, given what was stored of its offer before."""
    if found.launch_id is not None:
        # A stop is said before the start of the work, so a late start changes nothing of a stopping run.
        return {'phase'} if started and found.stop_run_id is None else set()
    # The first report is what says the PC holds the work.
    if found.daemon_state is None:
        return {'phase', 'reserved'}
    # Both reasons a PC gives are said as one, so only having one or not reads differently.
    return {'wait_reason'} if (report.wait_reason is None) != (found.wait_reason is None) else set()


async def take_end(
    db: AsyncSession, owner_id: UUID, generation: int, key: Key, report: EndReport, *, now: datetime
) -> tuple[ReportOutcome, Changes, results.Judged | None]:
    """Take the one end report of an offer, and say what verdict it recorded.

    A run that had already ended keeps its cause, and a finalized round its runs: then the report only closes the
    offer and frees the slot. An end the PC cannot confirm is stored with its slot held until it is confirmed later.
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
    exit_state = (
        report.termination
        if found.launch_id is not None and report.termination in ('confirmed', 'unconfirmed')
        else None
    )
    if found.closed_at is not None or (exit_state is None and report.termination != 'not_started'):
        return 'stale_dispatch', Changes(), None

    await _record_end_report(db, found, report, exit_state=exit_state, now=now)
    if found.run_status not in OPEN_STATUSES or round_row.phase == 'finalized':
        await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
        return 'accepted', Changes(), None
    if report.termination == 'not_started':
        await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
        stopped = found.stop_run_id is not None
        ended = Ended(
            found.job_id,
            found.run_id,
            found.round_id,
            found.project_id,
            waiting=found.run_status == 'waiting',
            stop_requested=stopped,
        )
        cause = 'human_stop' if stopped else rules.abort_cause(report.state, report.reason)
        return (
            'accepted',
            await end_runs(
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
    ran = results.ran_of(found)
    said = results.Report(
        producer=report.producer,
        state=report.state,
        reason=report.reason,
        observed_model=report.observed_model,
        applied_config_version=report.applied_config_version,
        output=report.output,
    )
    if exit_state == 'unconfirmed':
        version = await results.take_unconfirmed(db, ran, said)
        return 'accepted', Changes(runs=[RunChange(found.project_id, found.run_id, version)], work={'phase'}), None
    taken = await results.take(db, ran, said, now=now)
    runs = [RunChange(found.project_id, found.run_id, taken.run_version, ended=taken.ending)]
    if not taken.ended:
        # The PC's process is over, so its slot is free while the files follow on the open offer.
        await dispatch_crud.release_occupancy(db, found.job_id, found.no, now)
        # A stopping run goes on reading as stopping while its files are still coming.
        work: set[WorkChange] = set() if found.stop_run_id is not None else {'phase'}
        return 'accepted', Changes(runs=runs, work=work), None
    await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
    changed = await bump_rounds(db, owner_id, [(found.round_id, found.project_id)], now)
    return 'accepted', Changes(changed, runs, {'membership'}), taken.judged


async def _record_end_report(
    db: AsyncSession, found: Any, report: EndReport, *, exit_state: str | None, now: datetime
) -> None:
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
    if exit_state is not None:
        await launches_crud.record_exit_state(
            db,
            found.launch_id,
            state=exit_state,
            confirmed_at=report.observed_at if exit_state == 'confirmed' else None,
        )
    await dispatch_crud.set_job(db, found.job_id, state='terminal', wait_reason=None)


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
    updates: Sequence[TerminationUpdate] = (),
    now: datetime,
) -> tuple[list[Held], Changes]:
    """What was recorded for the offers the PC holds and the late confirmations it sent.

    Offers the PC was never made, or made by another registration, are left out. All held and confirmation
    assignments are read together, so the number of queries does not grow with how many there are. Only rounds of
    confirmations that will end a run are locked, and the state is read and judged again under those locks.
    """
    all_keys = list(dict.fromkeys([*keys, *(update.key for update in updates)]))
    offers = await _read_offers(db, owner_id, generation, all_keys)
    locked: set[UUID] = set()
    while await _lock_ending_rounds(db, offers, updates, locked):
        offers = await _read_offers(db, owner_id, generation, all_keys)
    accepted, changed_runs, ended_rounds = await _apply_updates(db, offers, updates, now=now)
    changed = await bump_rounds(db, owner_id, list(ended_rounds), now)
    held = _decisions(offers, all_keys, accepted)
    for row in await actions_crud.cancelled_offers(db, owner_id, generation):
        if str(row.job_id) in held_ids:
            continue
        await dispatch_crud.close_assignment(db, row.job_id, row.no, now, closed_by='server')
    return held, Changes(changed, changed_runs, {'membership'} if ended_rounds else set())


async def _read_offers(db: AsyncSession, owner_id: UUID, generation: int, keys: Sequence[Key]) -> dict[Key, Any]:
    rows = await launches_crud.offers(
        db, owner_id, generation, [(key.job_id, key.attempt_id, key.assignment_no) for key in keys]
    )
    return {Key(row.job_id, row.run_id, row.no): row for row in rows}


async def _lock_ending_rounds(
    db: AsyncSession,
    offers: Mapping[Key, Any],
    updates: Sequence[TerminationUpdate],
    locked: set[UUID],
) -> bool:
    ending = _ending_rounds(offers, updates)
    pending = {round_id: project_id for round_id, project_id in ending.items() if round_id not in locked}
    for round_id in sorted(pending):
        await rounds.lock_for_request(db, pending[round_id], round_id, changes_round=True)
    locked.update(pending)
    return bool(pending)


def _ending_rounds(offers: Mapping[Key, Any], updates: Sequence[TerminationUpdate]) -> dict[UUID, UUID]:
    ending: dict[UUID, UUID] = {}
    for update in updates:
        found = offers.get(update.key)
        if found is not None and _update_outcome(found, update) == 'end_run':
            ending[found.round_id] = found.project_id
    return ending


def _update_outcome(found: Any, update: TerminationUpdate) -> action_rules.TerminationUpdateOutcome:
    closure = _closure(found)
    return action_rules.termination_update_outcome(
        known_assignment=True,
        granted=found.launch_id is not None,
        stored_termination=result_rules.reported_termination(found.result),
        same_result_seq=found.result_seq is not None and found.result_seq == update.result_seq,
        already_confirmed=found.launch_exit_state == 'confirmed',
        closed_by_server=closure == 'closed_by_server',
        open_assignment=closure == 'open',
    )


async def _apply_updates(
    db: AsyncSession,
    offers: Mapping[Key, Any],
    updates: Sequence[TerminationUpdate],
    *,
    now: datetime,
) -> tuple[set[Key], list[RunChange], set[tuple[UUID, UUID]]]:
    accepted: set[Key] = set()
    changed_runs: list[RunChange] = []
    ended_rounds: set[tuple[UUID, UUID]] = set()
    for update in updates:
        found = offers.get(update.key)
        if found is None:
            continue
        outcome = _update_outcome(found, update)
        if outcome == 'ignore':
            continue
        if outcome == 'record_only':
            await _confirm_recorded_exit(db, found, update)
            await actions_crud.open_retries(db, [found.run_id], now)
            # The run had ended already; it no longer reads as an exit nobody confirmed.
            version = await dispatch_crud.bump_run(db, found.run_id)
            changed_runs.append(RunChange(found.project_id, found.run_id, version))
        elif outcome == 'end_run':
            changed_runs.append(await _end_confirmed_run(db, found, update, now=now))
            ended_rounds.add((found.round_id, found.project_id))
        accepted.add(update.key)
    return accepted, changed_runs, ended_rounds


def _decisions(offers: Mapping[Key, Any], keys: Sequence[Key], accepted: set[Key]) -> list[Held]:
    return [
        decision
        for key in keys
        if (found := offers.get(key)) is not None
        and (decision := _decision(found, key, accepted=key in accepted)) is not None
    ]


async def _confirm_recorded_exit(db: AsyncSession, found: Any, update: TerminationUpdate) -> None:
    assert found.launch_id is not None
    await launches_crud.record_exit_state(db, found.launch_id, state='confirmed', confirmed_at=update.observed_at)


async def _end_confirmed_run(db: AsyncSession, found: Any, update: TerminationUpdate, *, now: datetime) -> RunChange:
    await _confirm_recorded_exit(db, found, update)
    taken = await results.conclude_files(
        db,
        results.ran_of(found),
        found.result if isinstance(found.result, dict) else {},
        assigned_provider=str(found.assigned_provider),
        now=now,
    )
    # A confirmation never records a verdict, even for a run that had reported more than it could confirm.
    assert taken.judged is None
    await dispatch_crud.set_job(db, found.job_id, state='terminal', wait_reason=None)
    await dispatch_crud.close_assignment(db, found.job_id, found.no, now, closed_by='result')
    return RunChange(found.project_id, found.run_id, taken.run_version, ended=taken.ending)


def _closure(found: Any) -> action_rules.AssignmentClosure:
    if found.closed_at is None:
        return 'open'
    return 'closed_by_server' if found.closed_by == 'server' else 'closed_by_result'


def _decision(found: Any, key: Key, *, accepted: bool) -> Held | None:
    closure = _closure(found)
    if closure == 'closed_by_result' and found.result_hash is None:
        return None
    cancelled, resolved = action_rules.reconcile_answer(
        closure,
        stop_requested=found.stop_run_id is not None,
        waiting_cancelled=found.run_cause == 'waiting_cancelled',
    )
    return Held(
        key,
        found.start_request_id,
        cast('StartDecision', found.start_decision or 'not_seen'),
        found.result_seq,
        cancelled,
        resolved,
        accepted,
    )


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
        Ended(row.id, row.run_id, row.round_id, row.project_id, stop_requested=row.stop_run_id is not None)
        for row in await launches_crud.kept_offers(db, owner_id, before=before)
        if row.run_status == 'running'
    ]
    return await end_runs(db, owner_id, ended, cause='device_replaced', now=now)


async def release_replaced(db: AsyncSession, owner_id: UUID, *, before: int, now: datetime) -> None:
    """Close the offers earlier generations of the PC can no longer report on, and free the slots still held."""
    for row in await launches_crud.kept_offers(db, owner_id, before=before):
        await dispatch_crud.close_assignment(db, row.id, row.no, now, closed_by='server')


async def replaced_counts(db: AsyncSession, owner_id: UUID) -> dict[int, int]:
    return await launches_crud.ended_counts(db, owner_id, 'device_replaced')
