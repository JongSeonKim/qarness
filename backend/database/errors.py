from typing import TYPE_CHECKING, Literal

from sqlalchemy.exc import DBAPIError

if TYPE_CHECKING:
    from sqlalchemy.exc import IntegrityError

_UNIQUE_VIOLATION = '23505'

# Treat connection failures (08) and operator intervention (57) as inconclusive for COMMIT.
_CONNECTION_LOST_CLASSES = frozenset({'08', '57'})


class DatabaseOperationError(RuntimeError):
    pass


def is_unique_violation(exc: IntegrityError) -> bool:
    return getattr(exc.orig, 'sqlstate', None) == _UNIQUE_VIOLATION


def is_refused_by_server(exc: BaseException) -> bool:
    # Only a definite PostgreSQL refusal makes it safe to undo external effects after a failed COMMIT.
    if not isinstance(exc, DBAPIError) or exc.connection_invalidated:
        return False
    sqlstate = getattr(exc.orig, 'sqlstate', None)
    return isinstance(sqlstate, str) and len(sqlstate) == 5 and sqlstate[:2] not in _CONNECTION_LOST_CLASSES


def classify_probe_failure(exc: Exception) -> Literal['access_denied', 'unreachable'] | None:
    if not isinstance(exc, DBAPIError):
        return None
    sqlstate = getattr(exc.orig, 'sqlstate', '') or ''
    if sqlstate.startswith('28') or sqlstate == '42501':
        return 'access_denied'
    if sqlstate.startswith('08'):
        return 'unreachable'
    return None
