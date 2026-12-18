"""Create, clone, and drop the test run's PostgreSQL databases."""

import asyncio
import os
import re

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import URL, delete, event, inspect, table, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from tests.support.ci_setup_timing import setup_phase

if TYPE_CHECKING:
    from sqlalchemy.dialects.postgresql.asyncpg import AsyncAdapt_asyncpg_connection
    from sqlalchemy.engine import Connection, Dialect, Engine
    from sqlalchemy.pool import ConnectionPoolEntry, PoolResetState
    from sqlalchemy.sql.dml import Delete

# Each test database uses a small pool so workers can share one PostgreSQL server.
POOL_SIZE = 2
MAX_OVERFLOW = 2

_BASELINE_TABLES = frozenset({
    'alembic_version',
    'evidence_rule',
    'guide',
    'instance',
    'permission',
    'role',
    'role_permission',
})


def reset_statement(connection: Connection) -> Delete:
    """Build one PostgreSQL statement to empty every table outside the immutable baseline."""
    names = set(inspect(connection).get_table_names(schema='public')) - _BASELINE_TABLES
    deletes = [delete(table(name, schema='public')) for name in sorted(names)]
    return deletes[-1].add_cte(*(statement.cte() for statement in deletes[:-1]))


@dataclass(slots=True)
class WorkerConnections:
    checked_out: set[ConnectionPoolEntry] = field(default_factory=set)
    detached: set[AsyncAdapt_asyncpg_connection] = field(default_factory=set)


def configure_worker_pool(engine: AsyncEngine) -> WorkerConnections:
    """Reset returned PostgreSQL sessions and track any test connections left open."""
    connections = WorkerConnections()

    @event.listens_for(engine.sync_engine, 'do_connect')
    def disable_prepared_caches(
        _dialect: Dialect, _entry: ConnectionPoolEntry, _args: list[object], params: dict[str, object]
    ) -> None:
        # DISCARD ALL deallocates server statements, so neither client cache may reuse them.
        params.update(prepared_statement_cache_size=0, statement_cache_size=0)

    @event.listens_for(engine.sync_engine, 'checkout')
    def track_checkout(_connection: AsyncAdapt_asyncpg_connection, entry: ConnectionPoolEntry, _proxy: object) -> None:
        connections.checked_out.add(entry)

    @event.listens_for(engine.sync_engine, 'reset')
    def discard_session(
        connection: AsyncAdapt_asyncpg_connection, _entry: ConnectionPoolEntry, state: PoolResetState
    ) -> None:
        if state.terminate_only or connection.driver_connection.is_closed():
            return
        connection.rollback()
        connection.run_async(lambda driver: driver.execute('DISCARD ALL'))

    @event.listens_for(engine.sync_engine, 'checkin')
    def track_checkin(_connection: AsyncAdapt_asyncpg_connection | None, entry: ConnectionPoolEntry) -> None:
        connections.checked_out.discard(entry)

    @event.listens_for(engine.sync_engine, 'detach')
    def track_detach(connection: AsyncAdapt_asyncpg_connection, entry: ConnectionPoolEntry) -> None:
        # The pool can reuse the entry while the detached DBAPI connection is still open.
        connections.checked_out.discard(entry)
        connections.detached.add(connection)

    @event.listens_for(engine.sync_engine, 'close_detached')
    def track_detached_close(connection: AsyncAdapt_asyncpg_connection) -> None:
        connections.detached.discard(connection)

    return connections


async def dispose_with_open_connections(engine: AsyncEngine, connections: WorkerConnections) -> None:
    """Close both the idle pool and any sessions the test left open."""

    def invalidate_leftovers(_engine: Engine) -> None:
        for entry in tuple(connections.checked_out):
            entry.invalidate()
        connections.checked_out.clear()
        for connection in tuple(connections.detached):
            connection.terminate()
            connections.detached.discard(connection)

    event.listen(engine.sync_engine, 'engine_disposed', invalidate_leftovers)
    try:
        await engine.dispose()
    finally:
        event.remove(engine.sync_engine, 'engine_disposed', invalidate_leftovers)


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
    template = template_db_name()
    quoted_template = _require_test_database(template)
    if quoted == quoted_template:
        msg = 'refusing to replace the run template with its own clone'
        raise RuntimeError(msg)
    await drop_database(name)
    engine = _server_engine()
    try:
        async with engine.connect() as conn:
            # Queue clones of this run's template. Closing the maintenance connection releases the lock.
            await conn.execute(text('SELECT pg_advisory_lock(hashtextextended(:template, 0))'), {'template': template})
            await conn.execute(text(f'CREATE DATABASE {quoted} TEMPLATE {quoted_template}'))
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
    """Upgrade the named test database and check that head matches the models."""
    from alembic import command
    from alembic.config import Config

    from backend.core.path_conf import ALEMBIC_VERSION_DIR, PROJECT_ROOT

    _require_test_database(name)
    script_location = ALEMBIC_VERSION_DIR.parent
    pyproject = PROJECT_ROOT / 'pyproject.toml'
    for path in (
        pyproject,
        script_location / 'env.py',
        ALEMBIC_VERSION_DIR / '0001_baseline.py',
    ):
        if not path.is_file():
            msg = f'missing Alembic migration asset: {path}'
            raise RuntimeError(msg)

    config = Config(toml_file=pyproject, attributes={'database_url': _test_database_url().set(database=name)})
    command.upgrade(config, 'head')
    command.check(config)


def build_template() -> None:
    """Create an empty template database and upgrade it to the Alembic head."""
    name = template_db_name()
    try:
        with setup_phase('PostgreSQL template creation'):
            asyncio.run(create_database(name))
        with setup_phase('Alembic upgrade and drift check'):
            migrate(name)
    except BaseException:
        asyncio.run(drop_database(name))
        raise
