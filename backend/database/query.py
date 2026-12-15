from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CursorResult, any_, func, literal, select, true
from sqlalchemy.dialects.postgresql import ARRAY

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy import ColumnElement, Delete, Select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import InstrumentedAttribute
    from sqlalchemy.sql.selectable import _ForUpdateOfArgument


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


def for_share[*Ts](stmt: Select[*Ts]) -> Select[*Ts]:
    return stmt.with_for_update(read=True).execution_options(populate_existing=True)


def for_deletion[*Ts](stmt: Select[*Ts]) -> Select[*Ts]:
    """Also block new FK references while deleting a project and its children."""
    return stmt.with_for_update().execution_options(populate_existing=True)


async def delete_count(db: AsyncSession, stmt: Delete) -> int:
    """Report the number of rows removed by a set-based DELETE."""
    result = await db.execute(stmt.execution_options(synchronize_session=False))
    assert isinstance(result, CursorResult)
    return result.rowcount


async def count_rows(db: AsyncSession, queries: dict[str, Select[int]]) -> dict[str, int]:
    stmt = select(
        *(
            select(func.count()).select_from(rows.subquery()).scalar_subquery().label(name)
            for name, rows in queries.items()
        )
    )
    totals = (await db.execute(stmt)).mappings().one()
    return {name: totals[name] for name in queries}


async def lock_account_management(db: AsyncSession) -> None:
    """Serialize account administration, project creation and project deletion until commit."""
    await db.execute(select(func.pg_advisory_xact_lock(0x7161726E657373)))
