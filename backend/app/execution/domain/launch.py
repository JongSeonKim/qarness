"""Whether a PC may start the work it was given, and what an end without a start is called."""

from dataclasses import dataclass
from typing import Literal

type Denial = Literal['canceled', 'already_granted', 'capability_missing', 'not_permitted']
type StartOutcome = Literal['granted', 'stale_dispatch', 'spec_conflict'] | Denial

# What a PC's reason may say about a start that was allowed. Only the server refuses, and only the PC rejects before
# asking, so neither of those names applies once a start was allowed.
_CAUSES_AFTER_GRANT = frozenset({
    'grant_lost',
    'config_mismatch',
    'spawn_failed',
    'login_required',
    'model_mismatch',
    'timeout',
    'output_invalid',
    'outcome_unknown',
    'worker_error',
})


@dataclass(frozen=True, slots=True)
class Decision:
    """The answer already given for one offer."""

    request_id: str
    # None when the start was allowed.
    denial: Denial | None


@dataclass(frozen=True, slots=True)
class StartRequest:
    """One request to start, with everything it is judged against."""

    request_id: str
    # The PC named the offer that is open now, under this registration.
    current: bool
    same_specification: bool
    # The run is over although the offer is still open.
    run_ended: bool
    previous: Decision | None
    capable: bool
    permitted: bool


def judge_start(request: StartRequest) -> StartOutcome:
    """The first objection in the contract's order, or ``granted``.

    An offer is decided once. The request that was answered is answered the same way again, so that a lost answer can
    be asked for; any other request learns that the start was already given away.
    """
    if not request.current:
        return 'stale_dispatch'
    if not request.same_specification:
        return 'spec_conflict'
    previous = request.previous
    if previous is not None:
        if previous.denial is not None:
            return previous.denial
        return 'granted' if previous.request_id == request.request_id else 'already_granted'
    if request.run_ended:
        return 'canceled'
    if not request.capable:
        return 'capability_missing'
    return 'granted' if request.permitted else 'not_permitted'


def abort_cause(state: str, reason: str | None, *, granted: bool) -> str | None:
    """Why a run ended when the PC reports it never started the work, or nothing if the contract names no cause.

    ``state`` and ``reason`` are the PC's. A reason the contract does not know is a worker error after a start was
    allowed; before that, only a rejection and a configuration mismatch have a name.
    """
    if state == 'canceled':
        return None
    if not granted:
        if state == 'rejected':
            return 'start_rejected'
        return 'config_mismatch' if reason == 'config_mismatch' else None
    if state == 'rejected':
        return None
    return reason if reason in _CAUSES_AFTER_GRANT else 'worker_error'
