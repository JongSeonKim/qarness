"""How a stop request is delivered, shown, and turns an end report into a run's outcome."""

from typing import Literal

from backend.app.execution.domain import results

type StopPhase = Literal['requested', 'delivery_pending', 'terminating', 'evidence_pending', 'aborted']

PC_CUT = frozenset({'offline', 'reconnect_required', 'disconnected'})
STOP_RECEIVED_EVENTS = frozenset({'cancel_acknowledged', 'progress_stopping', 'result_stored'})


def stop_receives_at(event: str) -> bool:
    """Whether that event is the first moment a stop was received."""
    return event in STOP_RECEIVED_EVENTS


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


def cancel_requested(*, stop_requested: bool, waiting_cancelled: bool) -> bool:
    """Whether tasks.reconcile asks the PC to cancel this assignment."""
    return stop_requested or waiting_cancelled


def stopping_cause(
    state: str | None,
    reason: str | None,
    *,
    exit_confirmed: bool,
    valid_output: bool,
) -> str | None:
    """Why a stopped run may show an abort cause while its files are still coming."""
    if state is None or not exit_confirmed or state == 'canceled':
        return None
    judgment = results.judge(
        stop_requested=False,
        producer='daemon',
        assigned_provider='daemon',
        observed_model=None,
        requested_model='',
        state=state,
        reason=reason,
        valid_output=valid_output,
        verdict='PASS' if valid_output else None,
        summary='summary' if valid_output else '',
    )
    if judgment.verdict is not None:
        return None
    return judgment.cause
