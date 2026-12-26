from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from datetime import datetime

    from backend.app.console.domain.environment import Connection

WAIT_STALLED_SECONDS = 600

type Kind = Literal['judgment', 'proposal', 'execution_failed', 'review_failed', 'wait_stalled', 'notice']
type Tab = Literal['inbox', 'snoozed', 'done']
type Field = Literal['read', 'snoozed', 'completed']
type ChangeAnswer = Literal['INVALID_STATE', 'current', 'changed']

SHOWN_KINDS: tuple[Kind, ...] = ('judgment', 'execution_failed', 'wait_stalled', 'notice')
_COMPLETABLE: frozenset[Kind] = frozenset({'execution_failed', 'notice'})
_FAILURES = frozenset({
    'start_rejected',
    'not_permitted',
    'grant_lost',
    'config_mismatch',
    'spawn_failed',
    'device_replaced',
    'login_required',
    'model_mismatch',
    'timeout',
    'output_invalid',
    'outcome_unknown',
    'worker_error',
})


def makes_failed_item(cause: str, *, stop_requested: bool, round_finalized: bool) -> bool:
    return cause in _FAILURES and not (stop_requested or round_finalized)


def connection_lost_at(*, heard_at: datetime | None, approved_at: datetime) -> datetime:
    return heard_at or approved_at


def stalled_wait_due(
    connection: Connection, *, heard_at: datetime | None, approved_at: datetime, now: datetime
) -> bool:
    lost_at = connection_lost_at(heard_at=heard_at, approved_at=approved_at)
    return connection != 'connected' and (now - lost_at).total_seconds() >= WAIT_STALLED_SECONDS


def judge_change(kind: Kind, *, field: Field, wanted: bool, resolved: bool, held: bool) -> ChangeAnswer:
    if field == 'completed' and kind not in _COMPLETABLE:
        return 'INVALID_STATE'
    if (resolved and field != 'read') or held == wanted:
        return 'current'
    return 'changed'
