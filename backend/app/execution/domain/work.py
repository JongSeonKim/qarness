"""Where one open run stands for its requester, and what a change to it is called."""

from typing import Literal

from backend.app.execution.domain import stop as stop_rules

# A run that started or ended being open work, one allowed to start, one the PC came to hold or no longer holds
# before its start, and what else reads differently of a run that stays where it was.
type WorkChange = Literal['membership', 'state', 'reserved', 'phase', 'wait_reason']
type Phase = Literal[
    'queued', 'offered', 'reserved', 'starting', 'executing', 'stopping', 'finishing', 'exit_unconfirmed'
]

WAITING_PHASES: frozenset[Phase] = frozenset({'queued', 'offered', 'reserved'})


def phase(
    *,
    run_status: str,
    offered: bool,
    reported: bool,
    granted: bool,
    started: bool,
    stop_requested: bool,
    termination: str | None,
    connection: str,
) -> Phase:
    """The phase of a run that has not ended.

    A waiting one is offered once the PC was given it and reserved once the PC reports holding it. A running one is
    said to have an unconfirmed exit first, then to be stopping, then to be finishing its files.
    """
    if run_status == 'waiting':
        if not offered:
            return 'queued'
        return 'reserved' if reported else 'offered'
    if stop_rules.exit_unconfirmed(
        run_status=run_status,
        granted=granted,
        connection=connection,
        termination=termination,
        later_confirmed=False,
    ):
        return 'exit_unconfirmed'
    if stop_requested:
        return 'stopping'
    if termination == 'confirmed':
        return 'finishing'
    return 'executing' if started else 'starting'
