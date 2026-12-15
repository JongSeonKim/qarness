"""Provision a PostgreSQL database for the current pytest run and worker."""

import re

from typing import TYPE_CHECKING

import pytest

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@pytest.fixture(scope='session')
async def disposable_postgres_database() -> AsyncIterator[None]:
    """Create a test-owned database and dispose its pool before dropping it."""
    from backend.database.db import async_engine

    url = async_engine.url
    name = url.database
    if (
        (url.host, url.port, url.username) != ('127.0.0.1', 59432, 'qarness_web_test')
        or not name
        or len(name) > 63
        or not re.fullmatch(r'qarness_web_test_test_[a-zA-Z0-9_]+', name)
    ):
        raise RuntimeError('Refusing to provision a database outside the qarness-web-ci test namespace')

    maintenance = create_async_engine(
        url.set(database='postgres'),
        isolation_level='AUTOCOMMIT',
        poolclass=NullPool,
    )
    try:
        async with maintenance.connect() as connection:
            await connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
            try:
                yield
            finally:
                await async_engine.dispose()
                await connection.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        await maintenance.dispose()
