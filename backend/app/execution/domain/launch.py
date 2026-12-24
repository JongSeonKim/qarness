"""Whether a PC may start the work it was given, and what an end without a start is called."""

from dataclasses import dataclass
from typing import Literal

type Denial = Literal['canceled', 'already_granted', 'capability_missing', 'not_permitted']
type StartOutcome = Literal['granted', 'stale_dispatch', 'spec_conflict'] | Denial

# The reasons a PC's failure to start keeps as the cause of the run.
_NAMED_FAILURES = frozenset({'grant_lost', 'config_mismatch', 'spawn_failed'})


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


def abort_cause(state: str, reason: str | None) -> str:
    """Why a run ended when the PC reports it never started the work, whether or not the start had been allowed.

    ``state`` and ``reason`` are the PC's.
    """
    if state == 'failed' and reason is not None and reason in _NAMED_FAILURES:
        return reason
    return 'start_rejected'
