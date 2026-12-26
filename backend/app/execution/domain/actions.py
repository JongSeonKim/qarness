from typing import TYPE_CHECKING, Literal

from backend.app.execution.domain import stop as stop_rules
from backend.common.daemon_contract import CLOCK_SKEW_SECONDS

if TYPE_CHECKING:
    from datetime import datetime

type ActionOutcome = Literal[
    'accept', 'ATTEMPT_CHANGED', 'ALREADY_ENDED', 'USE_STOP', 'STOP_REQUESTED', 'INVALID_STATE'
]
type ClosedResultOutcome = Literal['same_response', 'result_conflict', 'stale_dispatch']
type AssignmentClosure = Literal['open', 'closed_by_result', 'closed_by_server']
type TerminationUpdateOutcome = Literal['left_out', 'ignore', 'accept_without_change', 'record_only', 'end_run']
type CleanupDenial = Literal['ended', 'waiting', 'use_stop', 'no_permission']


def cleanup_allowed(*, connection: str, termination: str | None) -> bool:
    return connection in stop_rules.PC_CUT or termination == 'unconfirmed'


def cleanup_denial(*, status: str, connection: str, termination: str | None, can_write: bool) -> CleanupDenial | None:
    if status in ('recorded', 'aborted'):
        return 'ended'
    if status == 'waiting':
        return 'waiting'
    if not cleanup_allowed(connection=connection, termination=termination):
        return 'use_stop'
    return None if can_write else 'no_permission'


def provider_slot_empty(
    *, cleaned_at: datetime, observed_at: datetime, received_at: datetime, used: int | None
) -> bool:
    # A delayed pre-cleanup report can arrive after cleanup. Allow for PC clock skew before trusting it.
    return used == 0 and received_at > cleaned_at and (observed_at - cleaned_at).total_seconds() > CLOCK_SKEW_SECONDS


def judge_action(
    action: Literal['cancel', 'stop', 'cleanup'],
    *,
    status: str,
    attempt_matches: bool,
    stop_requested: bool,
    cleanable: bool = False,
) -> ActionOutcome:
    if not attempt_matches:
        return 'ATTEMPT_CHANGED'
    if status in ('recorded', 'aborted'):
        return 'ALREADY_ENDED'
    if action == 'cancel':
        if status == 'running':
            return 'USE_STOP'
        return 'accept'
    if status == 'waiting':
        return 'INVALID_STATE'
    if action == 'cleanup':
        return 'accept' if cleanable else 'USE_STOP'
    if stop_requested:
        return 'STOP_REQUESTED'
    return 'accept'


def closed_result_answer(*, closed_by: str, stored: bool, same: bool) -> ClosedResultOutcome:
    if stored and same:
        return 'same_response'
    return 'result_conflict' if closed_by == 'result' else 'stale_dispatch'


def reconcile_answer(
    assignment: AssignmentClosure, *, stop_requested: bool, waiting_cancelled: bool
) -> tuple[bool, bool]:
    return stop_rules.cancel_requested(
        stop_requested=stop_requested, waiting_cancelled=waiting_cancelled
    ), assignment == 'closed_by_server'


def termination_update_outcome(
    *,
    known_assignment: bool,
    granted: bool,
    stored_termination: str | None,
    same_result_seq: bool,
    already_confirmed: bool,
    closed_by_server: bool,
    open_assignment: bool,
) -> TerminationUpdateOutcome:
    if not known_assignment:
        return 'left_out'
    if not granted:
        return 'ignore'
    if stored_termination is not None and not same_result_seq:
        return 'ignore'
    if already_confirmed:
        return 'accept_without_change'
    if closed_by_server:
        return 'record_only'
    if open_assignment and stored_termination == 'unconfirmed':
        return 'end_run'
    return 'ignore'
