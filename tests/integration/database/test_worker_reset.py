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

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


@pytest.fixture
async def check_session_reset(postgres_enabled: None) -> AsyncGenerator[None]:
    """Inspect the worker database after the preceding test scope has torn down."""
    yield
    async with async_engine.connect() as next_test, async_engine.connect() as other:
        state = (
            await next_test.scalar(text('SHOW lock_timeout')),
            await next_test.scalar(text("SELECT to_regclass('pg_temp.worker_reset_probe') IS NULL")),
            await other.scalar(text('SELECT pg_try_advisory_xact_lock(48213)')),
        )
        assert state == ('0', True, True), 'The next test must see default settings, no temp table, and an unlocked key'


@pytest.fixture
def observed_worker_db(request: pytest.FixtureRequest, check_session_reset: None) -> async_sessionmaker[AsyncSession]:
    """Set up the observer first so its check runs after isolated_db teardown."""
    return request.getfixturevalue('isolated_db')


async def test_worker_reset_clears_postgres_session_state(observed_worker_db: async_sessionmaker[AsyncSession]) -> None:
    """Commit session-level changes and let the real worker fixture clear the pool."""
    async with observed_worker_db.begin() as db:
        await db.execute(text('SELECT pg_advisory_lock(48213)'))
        await db.execute(text("SET lock_timeout = '137ms'"))
        await db.execute(text('CREATE TEMP TABLE worker_reset_probe (value integer)'))
        await db.execute(text('INSERT INTO worker_reset_probe VALUES (1)'))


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
