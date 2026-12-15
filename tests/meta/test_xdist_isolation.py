import os

from typing import TYPE_CHECKING

import pytest

from sqlalchemy import text

from tests.fixtures.db import committed_database

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


async def test_worker_database_is_isolated_from_per_test_clone(test_engine: AsyncEngine) -> None:
    """Connect to this worker's database and clone the run template without copying worker writes."""
    run_id = os.environ['QARNESS_WEB_TEST_RUN_ID']
    worker = os.environ.get('PYTEST_XDIST_WORKER', 'master')
    expected_worker = f'qarness_web_test_test_{run_id}'
    if worker != 'master':
        expected_worker += f'_{worker}'

    async with test_engine.begin() as connection:
        assert await connection.scalar(text('SELECT current_database()')) == expected_worker
        await connection.execute(text('CREATE TABLE xdist_isolation_probe (id int)'))

    try:
        async with committed_database() as sessions, sessions() as session:
            assert await session.scalar(text('SELECT current_database()')) != expected_worker
            assert not await session.scalar(text("SELECT to_regclass('xdist_isolation_probe') IS NOT NULL"))
    finally:
        async with test_engine.begin() as connection:
            await connection.execute(text('DROP TABLE xdist_isolation_probe'))
