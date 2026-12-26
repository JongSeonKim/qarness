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
    # None grants access to all projects. An empty collection must match none.
    return true() if ids is None else id_in(column, ids)


def for_no_key_update[*Ts](stmt: Select[*Ts], *, of: _ForUpdateOfArgument | None = None) -> Select[*Ts]:
    # FOR NO KEY UPDATE permits foreign-key checks. Refresh cached rows after waiting for the lock
    # and use OF to avoid locking unrelated tables in joins.
    return stmt.with_for_update(key_share=True, of=of).execution_options(populate_existing=True)
