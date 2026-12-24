"""Which answer a person gets when asking to cancel a waiting run or stop a running one."""

from typing import Literal

from backend.app.execution.domain import stop as stop_rules

type ActionOutcome = Literal[
    'accept', 'ATTEMPT_CHANGED', 'ALREADY_ENDED', 'USE_STOP', 'STOP_REQUESTED', 'INVALID_STATE'
]
type ClosedResultOutcome = Literal['same_response', 'result_conflict', 'stale_dispatch']
type AssignmentClosure = Literal['open', 'closed_by_result', 'closed_by_server']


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
