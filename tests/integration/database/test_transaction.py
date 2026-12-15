"""Exercise transaction outcomes on the disposable qarness-web-ci PostgreSQL service."""

from contextlib import AsyncExitStack, aclosing
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.database.db import get_read_db, session_transaction
from backend.database.rollback_cleanup import undo_if_rolled_back
from tests.support.database import clone_template, drop_database, process_db_name, template_db_name

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('refused', [False, True])
async def test_commit_outcome_controls_rollback_cleanup(
    isolated_db: async_sessionmaker[AsyncSession], *, refused: bool
) -> None:
    """Keep committed side effects and undo them when a deferred constraint refuses the commit."""
    undo = Mock()
    async with isolated_db() as session:
        await session.execute(text('CREATE TEMP TABLE evidence (id int UNIQUE DEFERRABLE INITIALLY DEFERRED)'))
        await session.commit()
        if refused:
            with pytest.raises(IntegrityError):
                async with session_transaction(session):
                    await session.execute(text('INSERT INTO evidence VALUES (1), (1)'))
                    undo_if_rolled_back(session, undo)
            undo.assert_called_once_with()
        else:
            async with session_transaction(session):
                await session.execute(text('INSERT INTO evidence VALUES (1)'))
                undo_if_rolled_back(session, undo)
            undo.assert_not_called()

        assert await session.scalar(text('SELECT count(*) FROM evidence')) == (0 if refused else 1)
        await session.execute(text('DROP TABLE evidence'))
        await session.commit()


@pytest.mark.usefixtures('postgres_enabled')
async def test_read_session_is_repeatable_read_and_read_only() -> None:
    """Open a consistent read-only snapshot through the app's default engine outside the template."""
    from backend.database.db import async_engine, get_session_factory

    name = process_db_name()
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(drop_database, name)
        await clone_template(name)
        cleanup.push_async_callback(async_engine.dispose)
        sessions = await cleanup.enter_async_context(aclosing(get_read_db(get_session_factory())))
        session = await anext(sessions)
        assert await session.scalar(text('SELECT current_database()')) != template_db_name()
        assert await session.scalar(text('SHOW transaction_isolation')) == 'repeatable read'
        assert await session.scalar(text('SHOW transaction_read_only')) == 'on'
