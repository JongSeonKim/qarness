"""Create, clone, and drop the test run's PostgreSQL databases."""

import asyncio
import os
import re

from contextlib import contextmanager
from typing import TYPE_CHECKING

from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

if TYPE_CHECKING:
    from collections.abc import Generator

TEMPLATE_SUFFIX = 'template'

# Pools for the per-worker test databases; many workers share one PostgreSQL server.
POOL_SIZE = 2
MAX_OVERFLOW = 2

# PostgreSQL refuses to clone a template while another clone holds it (55006).
_OBJECT_IN_USE = '55006'
_CLONE_RETRIES = 15
_CLONE_BACKOFF_SECONDS = 0.15


@contextmanager
def _env_var(name: str, value: str) -> Generator[None]:
    previous = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def _require_test_database(name: str) -> str:
    """Refuse DDL on any database outside this run's test namespace."""
    run_id = os.environ['QARNESS_WEB_TEST_RUN_ID']
    if (
        len(name) > 63
        or not re.fullmatch(rf'qarness_web_test_test_{re.escape(run_id)}(_[a-zA-Z0-9_]+)?', name, flags=re.ASCII)
        or not re.fullmatch(r'[a-zA-Z0-9_]+', run_id)
    ):
        msg = f'refusing to touch non-test database {name!r}'
        raise RuntimeError(msg)
    return '"' + name.replace('"', '""') + '"'


def _test_database_url() -> URL:
    from backend.database.db import create_database_url

    url = create_database_url(unittest=True)
    if (url.host, url.port, url.username) != ('127.0.0.1', 59432, 'qarness_web_test'):
        msg = 'refusing to connect outside the qarness-web-ci PostgreSQL service'
        raise RuntimeError(msg)
    return url


def _server_engine() -> AsyncEngine:
    """Connect to the maintenance database; CREATE and DROP DATABASE run outside a transaction."""
    return create_async_engine(
        _test_database_url().set(database='postgres'), isolation_level='AUTOCOMMIT', poolclass=NullPool
    )


def engine_for(name: str | None = None) -> AsyncEngine:
    """An engine with the test pool for database ``name``, or this process's database when None."""
    from backend.database.db import create_database_async_engine

    url = _test_database_url()
    name = process_db_name() if name is None else name
    _require_test_database(name)
    return create_database_async_engine(url.set(database=name), pool_size=POOL_SIZE, max_overflow=MAX_OVERFLOW)


async def _terminate_connections(conn: AsyncConnection, name: str) -> None:
    await conn.execute(
        text(
            'SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :name AND pid <> pg_backend_pid()'
        ),
        {'name': name},
    )


def process_db_name() -> str:
    """The database this pytest process (an xdist worker, or the only process) tests against."""
    from backend.database.db import create_database_url

    return str(create_database_url(unittest=True).database)


def template_db_name() -> str:
    """Resolve the run's template name without changing the process's worker suffix."""
    with _env_var('PYTEST_XDIST_WORKER', TEMPLATE_SUFFIX):
        return process_db_name()


async def drop_database(name: str) -> None:
    """Disconnect clients and drop a database within this test run's namespace."""
    quoted = _require_test_database(name)
    engine = _server_engine()
    try:
        async with engine.connect() as conn:
            await _terminate_connections(conn, name)
            await conn.execute(text(f'DROP DATABASE IF EXISTS {quoted}'))
    finally:
        await engine.dispose()


async def clone_template(name: str) -> None:
    """Create ``name`` as a fresh copy of the migrated template, replacing any leftover."""
    await drop_database(name)
    quoted = _require_test_database(name)
    quoted_template = _require_test_database(template_db_name())
    engine = _server_engine()
    try:
        for attempt in range(_CLONE_RETRIES):
            try:
                async with engine.connect() as conn:
                    await conn.execute(text(f'CREATE DATABASE {quoted} TEMPLATE {quoted_template}'))
            except Exception as exc:
                pgcode = getattr(getattr(exc, 'orig', exc), 'pgcode', None)
                if pgcode != _OBJECT_IN_USE or attempt == _CLONE_RETRIES - 1:
                    raise
                await asyncio.sleep(_CLONE_BACKOFF_SECONDS * (attempt + 1))
            else:
                return
    finally:
        await engine.dispose()


async def create_database(name: str) -> None:
    """Create ``name`` as an empty database, replacing any leftover."""
    await drop_database(name)
    engine = _server_engine()
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE {_require_test_database(name)}'))
    finally:
        await engine.dispose()


def migrate(name: str, revision: str = 'head', *, downgrade: bool = False) -> None:
    """Upgrade, or downgrade, test database ``name`` to ``revision`` with Alembic.

    ``backend/alembic/env.py`` resolves its URL from the same environment, so
    pointing the worker suffix at ``name`` retargets the migration. Alembic runs
    its own event loop: call this where no loop is running, such as a worker
    thread. Its engine is disposed on completion.
    """
    from alembic import command
    from alembic.config import Config

    from backend.core.conf import settings
    from backend.core.path_conf import ALEMBIC_VERSION_DIR

    _require_test_database(name)
    prefix = f'{settings.DATABASE_NAME}_test_{os.environ["QARNESS_WEB_TEST_RUN_ID"]}_'
    if not name.startswith(prefix):
        msg = f'{name!r} is not addressable through the worker suffix'
        raise RuntimeError(msg)
    # The initial schema has yet to land. A freshly created database is already at head.
    if not ALEMBIC_VERSION_DIR.parent.exists() and revision == 'head' and not downgrade:
        return
    _test_database_url()
    # alembic.ini is not loaded because it also reconfigures logging inside pytest.
    config = Config()
    config.set_main_option('script_location', str(ALEMBIC_VERSION_DIR.parent))
    config.set_main_option('path_separator', 'os')
    with _env_var('PYTEST_XDIST_WORKER', name.removeprefix(prefix)):
        if downgrade:
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)


def build_template() -> None:
    """Create an empty template database and upgrade it to the Alembic head."""
    name = template_db_name()
    asyncio.run(create_database(name))
    try:
        migrate(name)
    except BaseException:
        asyncio.run(drop_database(name))
        raise
