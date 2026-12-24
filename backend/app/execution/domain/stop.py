"""How a stop request is delivered, shown, and turns an end report into a run's outcome."""

from typing import Literal

from backend.app.execution.domain import results

type StopPhase = Literal['requested', 'delivery_pending', 'terminating', 'evidence_pending', 'aborted']
type RecoveryState = Literal['idle', 'in_progress', 'unknown']

PC_CUT = frozenset({'offline', 'reconnect_required', 'disconnected'})


def exit_unconfirmed(
    *,
    run_status: str,
    granted: bool,
    connection: str,
    termination: str | None,
    later_confirmed: bool,
) -> bool:
    """Whether a running attempt's exit was not confirmed yet."""
    if run_status != 'running' or not granted or later_confirmed or termination == 'confirmed':
        return False
    return termination == 'unconfirmed' or connection in PC_CUT


def phase(
    *,
    run_ended: bool,
    received: bool,
    connection: str,
    termination: str | None,
    later_confirmed: bool,
) -> StopPhase:
    """The stop's display phase, decided at read time instead of being stored."""
    if run_ended:
        return 'aborted'
    if termination == 'confirmed' or later_confirmed:
        return 'evidence_pending'
    if received:
        return 'terminating'
    if connection == 'connected':
        return 'requested'
    return 'delivery_pending'


def pending_evidence(*, run_ended: bool, stop_requested: bool, has_result: bool, count: int) -> int | None:
    """The files left to settle, or nothing before a stopped run's result is stored."""
    if run_ended:
        return 0
    if stop_requested and not has_result:
        return None
    return count


def evidence_recovery(
    *,
    run_status: str,
    granted: bool,
    connection: str,
    unsettled_files: int,
    session_started_after_result: bool,
) -> RecoveryState:
    """Whether files of a running attempt are being recovered in a new session of its PC."""
    if run_status != 'running' or not granted:
        return 'idle'
    if connection != 'connected':
        return 'unknown'
    if unsettled_files == 0:
        return 'idle'
    if session_started_after_result:
        return 'in_progress'
    return 'idle'


def cancel_requested(*, stop_requested: bool, waiting_cancelled: bool) -> bool:
    """Whether tasks.reconcile asks the PC to cancel this assignment."""
    return stop_requested or waiting_cancelled


def stopping_cause(
    state: str | None,
    reason: str | None,
    *,
    producer: str,
    assigned_provider: str,
    observed_model: str | None,
    requested_model: str,
    exit_confirmed: bool,
    valid_output: bool,
) -> str | None:
    """Why a stopped run may show an abort cause while its files are still coming."""
    if state is None or not exit_confirmed or state == 'canceled':
        return None
    judgment = results.judge(
        stop_requested=False,
        producer=producer,
        assigned_provider=assigned_provider,
        observed_model=observed_model,
        requested_model=requested_model,
        state=state,
        reason=reason,
        valid_output=valid_output,
        verdict='PASS' if valid_output else None,
        summary='summary' if valid_output else '',
    )
    if judgment.verdict is not None:
        return None
    return judgment.cause
