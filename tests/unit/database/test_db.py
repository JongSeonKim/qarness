from unittest.mock import AsyncMock, Mock

import pytest

from sqlalchemy.ext.asyncio import AsyncSession

from backend.database.db import create_database_url, session_transaction
from backend.database.rollback_cleanup import undo_if_rolled_back

pytestmark = pytest.mark.unit


def test_database_url_namespaces_parallel_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep test runs and their workers separate from each other and the configured database."""
    monkeypatch.setenv('QARNESS_WEB_TEST_RUN_ID', 'run123')
    monkeypatch.setenv('PYTEST_XDIST_WORKER', 'master')
    assert create_database_url(unittest=True).database == 'qarness_web_test_test_run123'

    monkeypatch.setenv('PYTEST_XDIST_WORKER', 'gw2')
    assert create_database_url(unittest=True).database == 'qarness_web_test_test_run123_gw2'
    assert create_database_url().database == 'qarness_web_test'


async def test_failed_commit_with_unknown_outcome_keeps_side_effect() -> None:
    """Keep the cleanup callback from deleting a side effect that a lost commit may reference."""
    undo = Mock()
    async with AsyncSession() as session:
        session.commit = AsyncMock(side_effect=OSError('connection closed'))
        with pytest.raises(OSError, match='connection closed'):
            async with session_transaction(session):
                await session.begin()
                undo_if_rolled_back(session, undo)

        assert not session.in_transaction()

    undo.assert_not_called()


async def test_close_without_commit_cleans_up_side_effect() -> None:
    """Run pending cleanup once when closing an uncommitted session."""
    undo = Mock()
    async with AsyncSession() as session:
        await session.begin()
        undo_if_rolled_back(session, undo)

    undo.assert_called_once_with()
