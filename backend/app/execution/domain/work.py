from typing import Literal

from backend.app.execution.domain import stop as stop_rules

type WorkChange = Literal['membership', 'state', 'reserved', 'phase', 'wait_reason']
type Phase = Literal[
    'queued', 'offered', 'reserved', 'starting', 'executing', 'stopping', 'finishing', 'exit_unconfirmed'
]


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
