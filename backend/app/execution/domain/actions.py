"""Which answer a person gets when asking to cancel a waiting run or stop a running one."""

from typing import Literal

from backend.app.execution.domain import stop as stop_rules

type ActionOutcome = Literal[
    'accept', 'ATTEMPT_CHANGED', 'ALREADY_ENDED', 'USE_STOP', 'STOP_REQUESTED', 'INVALID_STATE'
]
type ClosedResultOutcome = Literal['same_response', 'result_conflict', 'stale_dispatch']
type AssignmentClosure = Literal['open', 'closed_by_result', 'closed_by_server']
type TerminationUpdateOutcome = Literal['left_out', 'ignore', 'accept_without_change', 'record_only', 'end_run']


def judge_action(
    action: Literal['cancel', 'stop'], *, status: str, attempt_matches: bool, stop_requested: bool
) -> ActionOutcome:
    """The action's answer, in the route contract's order."""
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
    if stop_requested:
        return 'STOP_REQUESTED'
    return 'accept'


def closed_result_answer(*, closed_by: str, stored: bool, same: bool) -> ClosedResultOutcome:
    """What an end report for a closed assignment is answered."""
    if stored and same:
        return 'same_response'
    return 'result_conflict' if closed_by == 'result' else 'stale_dispatch'


def reconcile_answer(
    assignment: AssignmentClosure, *, stop_requested: bool, waiting_cancelled: bool
) -> tuple[bool, bool]:
    """What tasks.reconcile answers for one assignment: whether to cancel, and whether it is already closed by us."""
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
    """What a PC's late confirmation does for one assignment, in the contract's order."""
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
