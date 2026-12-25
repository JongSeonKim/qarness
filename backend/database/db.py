import os

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends
from sqlalchemy import URL, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from backend.core.conf import settings
from backend.database.connection import configure_database_schema, database_connect_args
from backend.database.errors import DatabaseOperationError, is_refused_by_server
from backend.database.rollback_cleanup import keep_side_effects
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


def create_database_url(*, unittest: bool = False) -> URL:
    database = settings.DATABASE_NAME
    if unittest:
        parts = [database, 'test']
        for name in ('QARNESS_WEB_TEST_RUN_ID', 'PYTEST_XDIST_WORKER'):
            suffix = os.environ.get(name, '')
            if suffix and suffix != 'master':
                parts.append(suffix)
        database = '_'.join(parts)
    return _create_url(database)


def _create_url(database: str) -> URL:
    return URL.create(
        'postgresql+asyncpg',
        username=settings.DATABASE_USER,
        password=settings.DATABASE_PASSWORD,
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        database=database,
    )


def create_database_async_engine(
    url: str | URL,
    *,
    pool_size: int | None = None,
    max_overflow: int | None = None,
) -> AsyncEngine:
    engine = create_async_engine(
        url,
        echo=settings.DATABASE_ECHO,
        hide_parameters=True,
        pool_size=settings.DATABASE_POOL_SIZE if pool_size is None else pool_size,
        max_overflow=settings.DATABASE_MAX_OVERFLOW if max_overflow is None else max_overflow,
        pool_timeout=settings.DATABASE_POOL_TIMEOUT,
        pool_recycle=settings.DATABASE_POOL_RECYCLE,
        pool_pre_ping=True,
        connect_args=database_connect_args(settings.DATABASE_SSL_CA_FILE),
    )
    return configure_database_schema(engine, settings.DATABASE_SCHEMA)


def create_database_async_session(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, autoflush=False, expire_on_commit=False)


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    return async_db_session


type SessionFactory = async_sessionmaker[AsyncSession]
CurrentSessionFactory = Annotated[SessionFactory, Depends(get_session_factory)]


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with async_db_session() as session:
        yield session


CurrentSession = Annotated[AsyncSession, Depends(get_db)]


async def begin_read_snapshot(session: AsyncSession) -> None:
    await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))


async def begin_autocommit(session: AsyncSession) -> None:
    """Run each statement of this session on its own, with no transaction around it."""
    await session.connection(execution_options={'isolation_level': 'AUTOCOMMIT'})


@asynccontextmanager
async def open_request_session(sessions: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession]:
    try:
        async with sessions() as db:
            yield db
    except SQLAlchemyError:
        raise DatabaseOperationError from None


@asynccontextmanager
async def request_transaction(sessions: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession]:
    async with open_request_session(sessions) as db, db.begin():
        yield db


async def get_read_db(sessions: CurrentSessionFactory) -> AsyncGenerator[AsyncSession]:
    """Read one screen from a single PostgreSQL snapshot, after login activity has committed."""
    async with request_transaction(sessions) as session:
        await begin_read_snapshot(session)
        yield session


CurrentReadSession = Annotated[AsyncSession, Depends(get_read_db, scope='function')]


async def get_db_transaction(db: CurrentSession) -> AsyncGenerator[AsyncSession]:
    """Finish the request's writes before the response is sent.

    A commit that has started runs to its end even when the request is cancelled meanwhile, and the
    cancellation propagates afterwards. Side effects registered with ``undo_if_rolled_back`` follow the commit's
    outcome: kept when it committed, undone when PostgreSQL refused it, and kept when the outcome is unknown,
    such as when the connection was lost under the COMMIT. The request fails in the last two cases.
    """
    try:
        yield db
        await run_to_completion(_commit(db))
    except BaseException:
        await db.rollback()
        raise


# The same unit of work for a caller that answers after its writes fail, such as a page that draws its form again
# with the error: the writes are rolled back when the block raises, before the caller reads again.
session_transaction = asynccontextmanager(get_db_transaction)


async def _commit(db: AsyncSession) -> None:
    """Commit, keeping the transaction's side effects when the commit fails without PostgreSQL refusing it.

    Decided inside the step that runs to completion: a caller cancelled meanwhile receives the cancellation,
    not this error, and must not have to guess the outcome from it.
    """
    try:
        await db.commit()
    except BaseException as exc:
        if not is_refused_by_server(exc):
            keep_side_effects(db, reason=type(exc).__name__)
        raise


# A test run's own sessions never reach the development database.
SQLALCHEMY_DATABASE_URL = create_database_url(unittest=os.environ.get('TEST_ENV') == 'true')
async_engine = create_database_async_engine(SQLALCHEMY_DATABASE_URL)
async_db_session = create_database_async_session(async_engine)

CurrentSessionTransaction = Annotated[AsyncSession, Depends(get_db_transaction, scope='function')]
