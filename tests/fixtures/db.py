import os

from contextlib import AsyncExitStack
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from tests.support.database import (
    clone_template,
    configure_worker_pool,
    create_database,
    dispose_with_open_connections,
    drop_database,
    engine_for,
    process_db_name,
    reset_statement,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
    from sqlalchemy.sql.dml import Delete

    from tests.support.database import WorkerConnections


def pytest_configure(config: pytest.Config) -> None:
    """Register database isolation options and strict PostgreSQL checks."""
    config.addinivalue_line('markers', 'fresh_db: use a disposable database for changes to schema or baseline data')
    if os.environ.get('QARNESS_WEB_TEST_FAIL_ON_POSTGRES_SKIP') == '1':
        config.pluginmanager.register(_PostgresRunGuard())


class _PostgresRunGuard:
    def __init__(self) -> None:
        self._ran_postgres_test = False

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item: pytest.Item) -> Generator[None, pytest.TestReport, pytest.TestReport]:
        """Identify PostgreSQL reports on workers and turn skips into failures."""
        report = yield
        if isinstance(item, pytest.Function) and 'postgres_enabled' in item.fixturenames:
            if report.skipped:
                report.outcome = 'failed'
                vars(report).pop('wasxfail', None)
                report.longrepr = f'PostgreSQL test was skipped: {report.longrepr}'
            elif report.when == 'call':
                report.user_properties.append(('postgres_test_ran', True))
        return report

    @pytest.hookimpl(tryfirst=True)
    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Reject skips during collection of the database integration suite."""
        if report.skipped and report.nodeid.startswith('tests/integration/database/'):
            report.outcome = 'failed'
            report.longrepr = f'Database integration collection was skipped: {report.longrepr}'

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Record PostgreSQL test execution from local or worker reports."""
        if ('postgres_test_ran', True) in report.user_properties:
            self._ran_postgres_test = True

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Fail an otherwise successful run if the controller saw no PostgreSQL calls."""
        if hasattr(session.config, 'workerinput') or exitstatus != pytest.ExitCode.OK or self._ran_postgres_test:
            return
        reporter = session.config.pluginmanager.get_plugin('terminalreporter')
        if reporter is not None:
            reporter.write_sep('=', 'No PostgreSQL tests ran in strict mode', red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(scope='session')
def postgres_enabled() -> None:
    """Skip PostgreSQL fixtures unless the dedicated test service is enabled."""
    if os.environ.get('QARNESS_WEB_TEST_POSTGRES') != '1':
        pytest.skip('requires disposable qarness-web-ci PostgreSQL at 127.0.0.1:59432')


@pytest.fixture(scope='session')
async def _worker_database(
    postgres_enabled: None,
) -> AsyncGenerator[tuple[AsyncEngine, Delete, WorkerConnections]]:
    """Clone the database targeted by the application's test engine once per pytest process."""
    from backend.database.db import async_engine

    name = process_db_name()
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(drop_database, name)
        await clone_template(name)
        cleanup.push_async_callback(async_engine.dispose)
        connections = configure_worker_pool(async_engine)
        async with async_engine.connect() as connection:
            reset = await connection.run_sync(reset_statement)
        yield async_engine, reset, connections


@pytest.fixture
async def _worker_db(
    _worker_database: tuple[AsyncEngine, Delete, WorkerConnections],
) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Keep real commits visible within the test and remove committed data at teardown."""
    from backend.database.db import async_db_session

    engine, reset, connections = _worker_database
    try:
        yield async_db_session
    finally:
        if connections.checked_out or connections.detached:
            await dispose_with_open_connections(engine, connections)
        async with engine.begin() as connection:
            await connection.execute(reset)


@pytest.fixture
def isolated_db(request: pytest.FixtureRequest, postgres_enabled: None) -> async_sessionmaker[AsyncSession]:
    """Use the worker DB and return all connections before test teardown.

    Pool return clears session advisory locks, settings and temporary objects.
    Close detached connections explicitly. Teardown closes any pooled or detached
    connections still open and disposes the pool in that case.
    Use the fresh_db marker for changes to persistent schema or baseline data.
    """
    fixture = 'fresh_db' if request.node.get_closest_marker('fresh_db') else '_worker_db'
    return request.getfixturevalue(fixture)


@pytest.fixture
async def fresh_db(postgres_enabled: None) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Provide a disposable migrated database for tests that change schema or baseline data."""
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
