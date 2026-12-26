from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ColumnElement, any_, literal, true
from sqlalchemy.dialects.postgresql import ARRAY

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy import Select
    from sqlalchemy.orm import InstrumentedAttribute
    from sqlalchemy.sql.selectable import _ForUpdateOfArgument


type Predicate = ColumnElement[bool]


def id_in(
    column: InstrumentedAttribute[int] | InstrumentedAttribute[int | None], ids: Iterable[int]
) -> ColumnElement[bool]:
    """Bind the IDs as one bigint array so large batches fit asyncpg's parameter limit."""
    return column == any_(literal(list(ids), type_=ARRAY(BigInteger)))


def within(
    column: InstrumentedAttribute[int] | InstrumentedAttribute[int | None], ids: tuple[int, ...] | None
) -> ColumnElement[bool]:
    """Keep every row when ``ids`` is None, as for an actor that reaches every project, else the rows in ``ids``."""
    return true() if ids is None else id_in(column, ids)


def for_no_key_update[*Ts](stmt: Select[*Ts], *, of: _ForUpdateOfArgument | None = None) -> Select[*Ts]:
    """Serialize writers while allowing FK checks, refreshing any ORM rows already in the session.

    ``of`` limits the lock to the given tables when the statement joins rows it must not lock.
    """
    return stmt.with_for_update(key_share=True, of=of).execution_options(populate_existing=True)
