import os

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests.support.database import clone_template, create_database, drop_database, engine_for, process_db_name

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


@pytest.fixture(scope='session')
def postgres_enabled() -> None:
    """Skip PostgreSQL fixtures unless the dedicated test service is enabled."""
    if os.environ.get('QARNESS_WEB_TEST_POSTGRES') != '1':
        pytest.skip('requires disposable qarness-web-ci PostgreSQL at 127.0.0.1:59432')


@pytest.fixture(scope='session')
async def test_engine(postgres_enabled: None) -> AsyncGenerator[AsyncEngine]:
    """Engine bound to this process's database, cloned from the migrated template."""
    name = process_db_name()
    await clone_template(name)
    engine = engine_for()
    try:
        yield engine
    finally:
        await engine.dispose()
        await drop_database(name)


@pytest.fixture
async def test_db(test_engine: AsyncEngine) -> AsyncGenerator[AsyncSession]:
    """Session inside a transaction that is rolled back after the test.

    A commit, such as the request transaction's, only releases a savepoint, so
    nothing outlives the test.
    """
    from backend.database.db import create_database_async_session

    async with test_engine.connect() as connection:
        transaction = await connection.begin()
        session = create_database_async_session(test_engine)(
            bind=connection,
            join_transaction_mode='create_savepoint',
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()


@asynccontextmanager
async def committed_database() -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """A database of the test's own, cloned from the template, where commits are real.

    For concurrent sessions and for code that opens its own sessions through
    ``async_db_session``, which is pointed here for the test. The returned
    factory seeds and inspects committed rows.
    """
    from backend.database.db import async_db_session, async_engine, create_database_async_session

    name = f'{process_db_name()}_{uuid4().hex[:8]}'
    await clone_template(name)
    engine = engine_for(name)
    async_db_session.configure(bind=engine)
    try:
        yield create_database_async_session(engine)
    finally:
        async_db_session.configure(bind=async_engine)
        await engine.dispose()
        await drop_database(name)


@pytest.fixture
async def isolated_db(postgres_enabled: None) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """A committed database for requests and operations that use independent transactions."""
    async with committed_database() as sessions:
        yield sessions


@pytest.fixture
async def empty_db(postgres_enabled: None) -> AsyncGenerator[str]:
    """Name of a database of the test's own with no schema at all, for driving migrations.

    This bypasses the run template so tests can start before any migrations.
    """
    name = f'{process_db_name()}_empty_{uuid4().hex[:8]}'
    await create_database(name)
    try:
        yield name
    finally:
        await drop_database(name)


@pytest.fixture
async def empty_engine(empty_db: str) -> AsyncGenerator[AsyncEngine]:
    """An engine for ``empty_db``, disposed before the database is dropped."""
    engine = engine_for(empty_db)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def isolated_seed_db(isolated_db: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession]:
    """Seed committed records for requests that open independent database sessions."""
    async with isolated_db() as db:
        yield db
