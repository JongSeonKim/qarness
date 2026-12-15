import os

from contextlib import AsyncExitStack
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests.support.database import clone_template, create_database, drop_database, engine_for, process_db_name

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@pytest.fixture(scope='session')
def postgres_enabled() -> None:
    """Skip PostgreSQL fixtures unless the dedicated test service is enabled."""
    if os.environ.get('QARNESS_WEB_TEST_POSTGRES') != '1':
        pytest.skip('requires disposable qarness-web-ci PostgreSQL at 127.0.0.1:59432')


@pytest.fixture
async def isolated_db(postgres_enabled: None) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Clone a database for real commits and point application sessions at it."""
    from backend.database.db import async_db_session, async_engine, create_database_async_session

    name = f'{process_db_name()}_{uuid4().hex[:8]}'
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(drop_database, name)
        await clone_template(name)
        engine = engine_for(name)
        cleanup.push_async_callback(engine.dispose)
        cleanup.callback(async_db_session.configure, bind=async_engine)
        async_db_session.configure(bind=engine)
        yield create_database_async_session(engine)


@pytest.fixture
async def empty_db(postgres_enabled: None) -> AsyncGenerator[str]:
    """Provide a pristine, pre-migration database for first-install tests."""
    name = f'{process_db_name()}_empty_{uuid4().hex[:8]}'
    try:
        await create_database(name)
        yield name
    finally:
        await drop_database(name)
