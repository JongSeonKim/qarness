"""Exercise transaction outcomes on the disposable qarness-web-ci PostgreSQL service."""

import os

from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database.db import async_engine, get_read_db, session_transaction
from backend.database.rollback_cleanup import undo_if_rolled_back

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get('QARNESS_WEB_TEST_POSTGRES') != '1',
        reason='requires disposable qarness-web-ci PostgreSQL at 127.0.0.1:59432',
    ),
]


@pytest.fixture(scope='module', autouse=True)
async def dispose_engine() -> AsyncIterator[None]:
    """Close pooled PostgreSQL connections before the test stack stops."""
    yield
    await async_engine.dispose()


@pytest.mark.parametrize('refused', [False, True])
async def test_commit_outcome_controls_rollback_cleanup(*, refused: bool) -> None:
    """Keep committed side effects and undo them when a deferred constraint refuses the commit."""
    undo = Mock()
    async with async_engine.connect() as connection, AsyncSession(bind=connection) as session:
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


async def test_read_session_is_repeatable_read_and_read_only() -> None:
    """Open a consistent read-only PostgreSQL snapshot for a screen."""
    from backend.database.db import get_session_factory

    sessions = get_read_db(get_session_factory())
    try:
        session = await anext(sessions)
        assert await session.scalar(text('SHOW transaction_isolation')) == 'repeatable read'
        assert await session.scalar(text('SHOW transaction_read_only')) == 'on'
    finally:
        await sessions.aclose()
