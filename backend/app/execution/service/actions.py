"""Apply a person's request to cancel, stop or clean up a run, and record a PC's acknowledgement of a stop."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

from backend.app.execution.crud import actions as actions_crud
from backend.app.execution.crud import artifacts as artifacts_crud
from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.crud import queue_changes as queue_changes_crud
from backend.app.execution.domain import actions as action_rules
from backend.app.execution.model import runs as run_model
from backend.app.execution.service import rounds
from backend.app.execution.service import runs as runs_service
from backend.app.execution.service.dispatch import RunChange
from backend.app.execution.service.launches import Changes, Ended, bump_rounds, end_runs
from backend.common.control_connections import CancelNotice
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.model.dispatch import Assignment
    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class Target:
    run_id: UUID
    requester_id: UUID
    project_id: UUID
    round_id: UUID


async def find_target(db: AsyncSession, run_id: UUID) -> Target | None:
    row = await actions_crud.target(db, run_id)
    if row is None:
        return None
    return Target(row.run_id, row.requester_id, row.project_id, row.round_id)


@dataclass(frozen=True, slots=True)
class CancelResult:
    run_id: UUID
    ended_at: datetime
    changes: Changes
    notice: CancelNotice | None


@dataclass(frozen=True, slots=True)
class StopResult:
    display: runs_service.StopDisplay
    changes: Changes
    notice: CancelNotice | None


@dataclass(frozen=True, slots=True)
class CleanupResult:
    run_id: UUID
    recorded_at: datetime
    preserved_count: int
    exit_confirmed_at: datetime | None
    changes: Changes


def _notice(found: Any, assignment: Any) -> CancelNotice | None:
    if assignment is None:
        return None
    return CancelNotice(
        owner_id=found.requester_id,
        device_id=assignment.device_id,
        generation=assignment.generation,
        job_id=found.job_id,
        run_id=found.run_id,
        assignment_no=assignment.no,
    )


class _Locked(NamedTuple):
    found: Any
    run: run_model.Run
    job: run_model.Job
    assignment: Assignment | None


async def _lock_target(db: AsyncSession, run_id: UUID, *, changes_round: bool) -> _Locked:
    """Lock the round, the run, its TC work and the work's open offer, in that order, for a person's request."""
    initial = await actions_crud.target(db, run_id)
    if initial is None:
        raise ContractFailureError('NOT_FOUND')
    await rounds.lock_for_request(db, initial.project_id, initial.round_id, changes_round=changes_round)
    found = await actions_crud.target(db, run_id)
    if found is None:
        raise ContractFailureError('NOT_FOUND')
    run = await actions_crud.lock_run(db, run_id)
    assert run is not None
    job = await actions_crud.lock_job(db, found.job_id)
    assert job is not None
    return _Locked(found, run, job, await actions_crud.lock_open_assignment(db, found.job_id))


async def cancel_waiting(
    db: AsyncSession, run_id: UUID, *, expected_attempt_no: int, actor_id: UUID, now: datetime
) -> CancelResult:
    """End a waiting attempt, release its slot, keep its open offer, and tell the PC to cancel."""
    found, run, job, assignment = await _lock_target(db, run_id, changes_round=True)
    outcome = action_rules.judge_action(
        'cancel', status=run.status, attempt_matches=run.attempt == expected_attempt_no, stop_requested=False
    )
    if outcome != 'accept':
        raise ContractFailureError(outcome)
    if assignment is not None:
        await dispatch_crud.release_occupancy(db, job.id, assignment.no, now)
    # Without an offer nothing is released, but what waited behind this work may now be given.
    queue_changes_crud.note(db, found.requester_id)
    ended = Ended(job.id, run.id, found.round_id, found.project_id, waiting=True)
    changes = await end_runs(db, found.requester_id, [ended], cause='waiting_cancelled', now=now, actor_id=actor_id)
    return CancelResult(run_id=run.id, ended_at=now, changes=changes, notice=_notice(found, assignment))


async def request_stop(
    db: AsyncSession,
    run_id: UUID,
    *,
    expected_attempt_no: int,
    actor_id: UUID,
    reason: str | None,
    connection: str,
    now: datetime,
) -> StopResult:
    """Save a person's stop request for a running attempt and show its first stop view."""
    found, run, job, assignment = await _lock_target(db, run_id, changes_round=False)
    existing = await actions_crud.lock_stop(db, run.id)
    outcome = action_rules.judge_action(
        'stop',
        status=run.status,
        attempt_matches=run.attempt == expected_attempt_no,
        stop_requested=existing is not None,
    )
    if outcome != 'accept':
        raise ContractFailureError(outcome)
    received_at = now if assignment is not None and assignment.result_hash is not None else None
    await actions_crud.insert_stop(
        db,
        run_model.Stop(run_id=run.id, actor_id=actor_id, reason=reason, requested_at=now, received_at=received_at),
    )
    version = await dispatch_crud.bump_run(db, run.id)
    granted, termination = await actions_crud.launch_state(db, job.id)
    pending = await artifacts_crud.pending_count(db, job.id, assignment.no) if assignment is not None else 0
    display = runs_service.stop_display(
        run_id=run.id,
        run_status=run.status,
        granted=granted,
        stop_requested=True,
        received=received_at is not None,
        connection=connection,
        termination=termination,
        pending_count=pending,
    )
    assert display is not None
    return StopResult(
        display=display,
        # An exit nobody confirmed is still said before the stop.
        changes=Changes(
            runs=[RunChange(found.project_id, run.id, version)],
            work=set() if display.exit_unconfirmed else {'phase'},
        ),
        notice=_notice(found, assignment),
    )


async def record_cleanup(
    db: AsyncSession,
    run_id: UUID,
    *,
    expected_attempt_no: int,
    actor_id: UUID,
    reason: str | None,
    connection: str,
    now: datetime,
) -> CleanupResult:
    """End a running attempt without its PC: release the server's slot and close the offer against later reports.

    The PC's own slot is not touched. Evidence registered by now is what the run keeps.
    """
    found, run, job, assignment = await _lock_target(db, run_id, changes_round=True)
    _, termination = await actions_crud.launch_state(db, job.id)
    outcome = action_rules.judge_action(
        'cleanup',
        status=run.status,
        attempt_matches=run.attempt == expected_attempt_no,
        stop_requested=False,
        cleanable=action_rules.cleanup_allowed(connection=connection, termination=termination),
    )
    if outcome != 'accept':
        raise ContractFailureError(outcome)
    if assignment is not None:
        await dispatch_crud.close_assignment(db, job.id, assignment.no, now, closed_by='server')
    preserved = await artifacts_crud.count_evidence(db, run.id)
    # Already over for the next attempt when the PC confirmed the exit or its registration ended.
    over = termination == 'confirmed' or connection == 'disconnected'
    version = await launches_crud.abort_run(
        db,
        run.id,
        cause='cleanup',
        now=now,
        actor_id=actor_id,
        reason=reason,
        preserved_count=preserved,
        retry_open_at=now if over else None,
    )
    await dispatch_crud.set_job(db, job.id, state='terminal', wait_reason=None)
    round_changes = await bump_rounds(db, found.requester_id, [(found.round_id, found.project_id)], now)
    return CleanupResult(
        run_id=run.id,
        recorded_at=now,
        preserved_count=preserved,
        exit_confirmed_at=await actions_crud.exit_confirmed_at(db, job.id),
        changes=Changes(round_changes, [RunChange(found.project_id, run.id, version)], {'membership'}),
    )


async def acknowledge_stop(
    db: AsyncSession,
    run_id: UUID,
    *,
    owner_id: UUID,
    generation: int,
    job_id: UUID,
    assignment_no: int,
    now: datetime,
) -> Changes:
    """Record a PC's acknowledgement of tasks.cancel when this stop has not been received yet."""
    initial = await actions_crud.target(db, run_id)
    if initial is None or initial.requester_id != owner_id or initial.job_id != job_id:
        return Changes()
    await rounds.lock_for_request(db, initial.project_id, initial.round_id, changes_round=False)
    found = await actions_crud.target(db, run_id)
    if found is None or found.requester_id != owner_id or found.job_id != job_id:
        return Changes()
    run = await actions_crud.lock_run(db, run_id)
    assert run is not None
    job = await actions_crud.lock_job(db, job_id)
    assert job is not None
    assignment = await actions_crud.lock_assignment(db, job_id, assignment_no)
    if assignment is None or assignment.generation != generation:
        return Changes()
    stop = await actions_crud.lock_stop(db, run.id)
    if stop is None or stop.received_at is not None:
        return Changes()
    await actions_crud.record_stop_received(db, run.id, now)
    if run.status != 'running':
        return Changes()
    version = await dispatch_crud.bump_run(db, run.id)
    return Changes(runs=[RunChange(found.project_id, run.id, version)])
