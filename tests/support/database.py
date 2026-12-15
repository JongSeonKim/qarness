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

# Each test database uses a small pool so workers can share one PostgreSQL server.
POOL_SIZE = 2
MAX_OVERFLOW = 2

# An active session on the template blocks cloning (55006).
_OBJECT_IN_USE = '55006'
_CLONE_RETRIES = 3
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


def _run_db_prefix() -> str:
    run_id = os.environ['QARNESS_WEB_TEST_RUN_ID']
    if not re.fullmatch(r'[0-9a-f]{16}', run_id):
        msg = 'QARNESS_WEB_TEST_RUN_ID must be 16 lowercase hexadecimal digits'
        raise RuntimeError(msg)
    return f'qarness_web_test_test_{run_id}'


def _require_test_database(name: str) -> str:
    """Refuse DDL on any database outside this run's test namespace."""
    prefix = _run_db_prefix()
    if len(name) > 63 or not re.fullmatch(rf'{prefix}(_[a-zA-Z0-9_]+)?', name):
        msg = f'refusing to touch non-test database {name!r}'
        raise RuntimeError(msg)
    return f'"{name}"'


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


def engine_for(name: str) -> AsyncEngine:
    """Create an engine with the test pool for the named database."""
    from backend.database.db import create_database_async_engine

    url = _test_database_url()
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
    return f'{_run_db_prefix()}_template'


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
    quoted = _require_test_database(name)
    quoted_template = _require_test_database(template_db_name())
    if quoted == quoted_template:
        msg = 'refusing to replace the run template with its own clone'
        raise RuntimeError(msg)
    await drop_database(name)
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
    """Create a pristine database from template0, replacing any leftover."""
    quoted = _require_test_database(name)
    await drop_database(name)
    engine = _server_engine()
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE {quoted} TEMPLATE template0'))
    finally:
        await engine.dispose()


def migrate(name: str) -> None:
    """Upgrade the named test database to the Alembic head.

    Without backend/alembic, an empty database is already at head. Once the
    directory exists, missing migration assets fail setup. Alembic runs its
    own event loop and closes its migration connections before returning.
    """
    from alembic import command
    from alembic.config import Config

    from backend.core.path_conf import ALEMBIC_VERSION_DIR

    _require_test_database(name)
    script_location = ALEMBIC_VERSION_DIR.parent
    if not script_location.exists():
        return
    if not ALEMBIC_VERSION_DIR.is_dir():
        msg = f'missing Alembic versions directory: {ALEMBIC_VERSION_DIR}'
        raise RuntimeError(msg)

    # Import backend.database.db with its real worker suffix and check the endpoint.
    _test_database_url()
    suffix = name.removeprefix(_run_db_prefix()).removeprefix('_') or 'master'
    # Skip alembic.ini so it cannot reconfigure logging inside pytest.
    config = Config()
    config.set_main_option('script_location', str(script_location))
    config.set_main_option('path_separator', 'os')
    with _env_var('PYTEST_XDIST_WORKER', suffix):
        if process_db_name() != name:
            msg = f'{name!r} is not addressable through the worker suffix'
            raise RuntimeError(msg)
        command.upgrade(config, 'head')


def build_template() -> None:
    """Create an empty template database and upgrade it to the Alembic head."""
    name = template_db_name()
    try:
        asyncio.run(create_database(name))
        migrate(name)
    except BaseException:
        asyncio.run(drop_database(name))
        raise
