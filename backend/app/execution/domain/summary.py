"""What a round's cases add up to, counting each by its newest attempt only."""

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from backend.app.execution.domain import stop as stop_rules

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from uuid import UUID

type RoundPhase = Literal['in_progress', 'awaiting_review', 'finalized']


@dataclass(frozen=True, slots=True)
class LatestRuns:
    """Cases of one round whose newest attempts read the same."""

    # None for the cases that were never run.
    status: str | None
    verdict: str | None
    # Named for a running attempt only, whose PC decides how it reads.
    requester_id: UUID | None
    granted: bool
    stop_requested: bool
    termination: str | None
    cases: int


@dataclass(frozen=True, slots=True)
class Tally:
    waiting: int
    running: int
    # The running ones that are being stopped or whose exit is unconfirmed, and of those the unconfirmed ones.
    stopping: int
    unconfirmed: int
    ended: int
    unexecuted: int
    # The first verdicts of the recorded ones.
    verdicts: Mapping[str, int]


def tally(groups: Iterable[LatestRuns], connections: Mapping[UUID, str]) -> Tally:
    """Count one round's cases; a requester left out of ``connections`` has no PC."""
    statuses: Counter[str | None] = Counter()
    verdicts: Counter[str] = Counter()
    stopping = unconfirmed = 0
    for group in groups:
        statuses[group.status] += group.cases
        if group.status == 'recorded' and group.verdict is not None:
            verdicts[group.verdict] += group.cases
        if group.status != 'running' or group.requester_id is None:
            continue
        exit_unconfirmed = stop_rules.exit_unconfirmed(
            run_status=group.status,
            granted=group.granted,
            connection=connections.get(group.requester_id, 'none'),
            termination=group.termination,
            later_confirmed=False,
        )
        if group.stop_requested or exit_unconfirmed:
            stopping += group.cases
        if exit_unconfirmed:
            unconfirmed += group.cases
    return Tally(
        waiting=statuses['waiting'],
        running=statuses['running'],
        stopping=stopping,
        unconfirmed=unconfirmed,
        ended=statuses['recorded'] + statuses['aborted'],
        unexecuted=statuses[None],
        verdicts=verdicts,
    )


def round_phase(counted: Tally, *, finalized: bool) -> RoundPhase:
    """The phase a round is shown in; only finalization is stored."""
    if finalized:
        return 'finalized'
    if counted.ended and not (counted.waiting or counted.running or counted.unexecuted):
        return 'awaiting_review'
    return 'in_progress'
