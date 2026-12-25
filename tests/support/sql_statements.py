"""Record the SQL a test database receives."""

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy import event

if TYPE_CHECKING:
    from collections.abc import Generator

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@contextmanager
def statements_sent(
    isolated_db: async_sessionmaker[AsyncSession], *, starting: str | tuple[str, ...] = ''
) -> Generator[list[str]]:
    """Collect in order the statements sent while the block runs that begin with one of ``starting``."""
    engine = isolated_db.kw['bind'].engine
    sent: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        if statement.lstrip().startswith(starting):
            sent.append(statement)

    event.listen(engine, 'before_cursor_execute', record)
    try:
        yield sent
    finally:
        event.remove(engine, 'before_cursor_execute', record)
