from dataclasses import dataclass
from typing import Literal

type Denial = Literal['canceled', 'already_granted', 'capability_missing', 'not_permitted']
type StartOutcome = Literal['granted', 'stale_dispatch', 'spec_conflict'] | Denial

_NAMED_FAILURES = frozenset({'grant_lost', 'config_mismatch', 'spawn_failed'})


@dataclass(frozen=True, slots=True)
class Decision:
    request_id: str
    denial: Denial | None


@dataclass(frozen=True, slots=True)
class StartRequest:
    request_id: str
    current: bool
    same_specification: bool
    cancel_requested: bool
    previous: Decision | None
    reported: bool
    capable: bool
    permitted: bool


def judge_start(request: StartRequest) -> StartOutcome:
    # Replay a lost grant only for the same request. A post-grant report proves the PC received it.
    if not request.current:
        return 'stale_dispatch'
    if not request.same_specification:
        return 'spec_conflict'
    previous = request.previous
    if previous is not None and previous.denial is not None:
        return previous.denial
    if request.cancel_requested:
        return 'canceled'
    if previous is not None:
        repeated = previous.request_id == request.request_id and not request.reported
        return 'granted' if repeated else 'already_granted'
    if not request.capable:
        return 'capability_missing'
    return 'granted' if request.permitted else 'not_permitted'


def abort_cause(state: str, reason: str | None) -> str:
    if state == 'failed' and reason is not None and reason in _NAMED_FAILURES:
        return reason
    return 'start_rejected'
