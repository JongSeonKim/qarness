"""Technical classification of database errors.

Features translate these classes into their own business errors; nothing here knows about them.
"""

from typing import TYPE_CHECKING, Literal

from sqlalchemy.exc import DBAPIError

if TYPE_CHECKING:
    from sqlalchemy.exc import IntegrityError

# PostgreSQL's SQLSTATE for a unique constraint violation.
_UNIQUE_VIOLATION = '23505'

# SQLSTATE classes for a connection that failed (08) and for a server that is stopping (57). An error of these
# classes does not report what became of the statement it interrupted.
_CONNECTION_LOST_CLASSES = frozenset({'08', '57'})


class DatabaseOperationError(RuntimeError):
    """A database operation failed at the transaction boundary."""


def is_unique_violation(exc: IntegrityError) -> bool:
    """Tell whether a failed statement broke a unique constraint, as opposed to another integrity rule."""
    return getattr(exc.orig, 'sqlstate', None) == _UNIQUE_VIOLATION


def is_refused_by_server(exc: BaseException) -> bool:
    """Tell whether PostgreSQL itself answered a statement with an error over a connection that stayed up.

    For a COMMIT this means the transaction was rolled back. Any other failure, such as a lost or closed
    connection, a server that is stopping, or an error raised before the server answered, leaves open whether
    the statement took effect.
    """
    if not isinstance(exc, DBAPIError) or exc.connection_invalidated:
        return False
    sqlstate = getattr(exc.orig, 'sqlstate', None)
    return isinstance(sqlstate, str) and len(sqlstate) == 5 and sqlstate[:2] not in _CONNECTION_LOST_CLASSES


def classify_probe_failure(exc: Exception) -> Literal['access_denied', 'unreachable'] | None:
    """Classify a PostgreSQL probe failure without exposing driver details."""
    if not isinstance(exc, DBAPIError):
        return None
    sqlstate = getattr(exc.orig, 'sqlstate', '') or ''
    if sqlstate.startswith('28') or sqlstate == '42501':
        return 'access_denied'
    if sqlstate.startswith('08'):
        return 'unreachable'
    return None
