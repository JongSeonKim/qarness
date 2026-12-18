import re

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import func, select, table, text

from backend.app.catalog.model import Project, SutTarget
from backend.app.user.service import add_human
from backend.database.db import async_engine
from tests.support.database import reset_statement

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


@pytest.fixture
async def check_session_reset(postgres_enabled: None) -> AsyncGenerator[list[tuple[AsyncConnection, int]]]:
    """Inspect the worker database after the preceding test scope has torn down."""
    pool = async_engine.pool
    observed: list[tuple[AsyncConnection, int]] = []
    try:
        yield observed
        if all(connection.closed for connection, _ in observed):
            assert async_engine.pool is pool, 'Closing connections normally must preserve the pool'
        async with async_engine.connect() as next_test, async_engine.connect() as other:
            state = (
                await next_test.scalar(text('SHOW lock_timeout')),
                await next_test.scalar(text("SELECT to_regclass('pg_temp.worker_reset_probe') IS NULL")),
                await other.scalar(text('SELECT pg_try_advisory_xact_lock(48213)')),
            )
            assert state == ('0', True, True), (
                'The next test must see default settings, no temp table, and an unlocked key'
            )
            for _, pid in observed:
                assert (
                    await other.scalar(text('SELECT pid FROM pg_stat_activity WHERE pid = :pid'), {'pid': pid}) is None
                )
    finally:
        for connection, _ in observed:
            await connection.close()


@pytest.fixture
def observed_worker_db(
    request: pytest.FixtureRequest, check_session_reset: list[tuple[AsyncConnection, int]]
) -> async_sessionmaker[AsyncSession]:
    """Set up the observer first so its check runs after isolated_db teardown."""
    return request.getfixturevalue('isolated_db')


async def test_worker_reset_clears_postgres_session_state(observed_worker_db: async_sessionmaker[AsyncSession]) -> None:
    """Commit session-level changes and let the real worker fixture clear the pool."""
    async with observed_worker_db.begin() as db:
        await db.execute(text('SELECT pg_advisory_lock(48213)'))
        await db.execute(text("SET lock_timeout = '137ms'"))
        await db.execute(text('CREATE TEMP TABLE worker_reset_probe (value integer)'))
        await db.execute(text('INSERT INTO worker_reset_probe VALUES (1)'))


async def test_worker_reset_closes_unreturned_connection(
    observed_worker_db: async_sessionmaker[AsyncSession], check_session_reset: list[tuple[AsyncConnection, int]]
) -> None:
    """Leave a checked-out connection alive until the observer verifies that its backend has closed."""
    connection = await async_engine.connect()
    pid = await connection.scalar(text('SELECT pg_backend_pid()'))
    check_session_reset.append((connection, pid))
    await connection.execute(text('SELECT pg_advisory_lock(48213)'))
    await connection.execute(text("SET lock_timeout = '137ms'"))
    await connection.execute(text('CREATE TEMP TABLE worker_reset_probe (value integer)'))
    await connection.commit()
    await connection.execute(text('SELECT 1'))


@pytest.mark.parametrize('close_connection', [True, False], ids=['closed', 'unreturned'])
async def test_worker_reset_tracks_detached_connection(
    observed_worker_db: async_sessionmaker[AsyncSession],
    check_session_reset: list[tuple[AsyncConnection, int]],
    *,
    close_connection: bool,
) -> None:
    """Keep the pool on normal close and clean up a detached backend left open by the test."""
    connection = await async_engine.connect()
    pid = await connection.scalar(text('SELECT pg_backend_pid()'))
    check_session_reset.append((connection, pid))
    await connection.run_sync(lambda sync_connection: sync_connection.detach())
    await connection.execute(text('SELECT pg_advisory_lock(48213)'))
    await connection.execute(text("SET lock_timeout = '137ms'"))
    await connection.execute(text('CREATE TEMP TABLE worker_reset_probe (value integer)'))
    await connection.commit()
    await connection.execute(text('SELECT 1'))
    if close_connection:
        await connection.close()


async def test_worker_pool_reprepares_queries_on_the_same_connection(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Reuse a PostgreSQL session after DISCARD ALL and execute the same parameterized statement again."""
    statement = text('SELECT CAST(:value AS integer) + 1')
    async with isolated_db() as held:
        await held.execute(text('SELECT 1'))
        async with isolated_db() as first:
            pid = await first.scalar(text('SELECT pg_backend_pid()'))
            assert await first.scalar(statement, {'value': 1}) == 2
            await first.execute(text('PREPARE worker_reset_prepared AS SELECT 1'))
        async with isolated_db() as second:
            assert await second.scalar(text('SELECT pg_backend_pid()')) == pid
            assert await second.scalar(statement, {'value': 2}) == 3
            assert (
                await second.scalar(
                    text("SELECT name FROM pg_prepared_statements WHERE name = 'worker_reset_prepared'")
                )
                is None
            )


async def test_worker_reset_covers_the_migrated_schema(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Delete committed rows from every mutable table while preserving seeds and migration state."""
    baseline = {'alembic_version', 'evidence_rule', 'guide', 'instance', 'permission', 'role', 'role_permission'}
    project_id = uuid4()
    async with isolated_db.begin() as db:
        await add_human(db, email='reset-fixture@example.org', hashed_password='fixture', role='admin')
        db.add(Project(id=project_id, project_key='QA', name='Reset fixture'))
        await db.flush()
        db.add(SutTarget(project_id=project_id, name='default', url='https://sut.example.org', kind='none'))

    async with isolated_db.begin() as db:
        tables = set(
            await db.scalars(
                text(
                    'SELECT table_name FROM information_schema.tables '
                    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                )
            )
        )
        baseline_counts = {
            name: await db.scalar(select(func.count()).select_from(table(name, schema='public'))) for name in baseline
        }
        assert all(baseline_counts.values())

        sequences = set(
            await db.scalars(
                text(
                    "SELECT schemaname || '.' || sequencename FROM pg_catalog.pg_sequences "
                    "WHERE schemaname NOT IN ('pg_catalog', 'information_schema')"
                )
            )
        )
        unhandled_sequences = sequences - {'public.evidence_rule_revision_seq'}
        assert not unhandled_sequences, f'Worker reset must handle sequences: {sorted(unhandled_sequences)}'

        connection = await db.connection()
        reset = await connection.run_sync(reset_statement)
        sql = str(reset.compile(dialect=connection.dialect))
        targets = re.findall(r'\bDELETE FROM public\."?([a-z_][a-z_0-9]*)"?', sql)
        assert sorted(targets) == sorted(tables - baseline)

        await db.execute(reset)

    async with isolated_db() as db:
        for name in tables - baseline:
            assert await db.scalar(select(func.count()).select_from(table(name, schema='public'))) == 0, name
        for name, count in baseline_counts.items():
            assert await db.scalar(select(func.count()).select_from(table(name, schema='public'))) == count, name
