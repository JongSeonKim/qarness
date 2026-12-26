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


async def begin_read_snapshot(session: AsyncSession) -> None:
    await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))


async def begin_autocommit(session: AsyncSession) -> None:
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
    # Keep authorization and response data in one snapshot so a concurrent write cannot separate them.
    async with request_transaction(sessions) as session:
        await begin_read_snapshot(session)
        yield session


CurrentReadSession = Annotated[AsyncSession, Depends(get_read_db, scope='function')]


@asynccontextmanager
async def session_transaction(db: AsyncSession) -> AsyncGenerator[AsyncSession]:
    # Wait for COMMIT before rollback cleanup, even on cancellation. A lost reply may hide a committed
    # evidence row that still needs the uploaded object.
    try:
        yield db
        await run_to_completion(_commit(db))
    except BaseException:
        await db.rollback()
        raise


async def _commit(db: AsyncSession) -> None:
    # Decide cleanup inside the shielded step because a cancelled caller never sees the commit error.
    try:
        await db.commit()
    except BaseException as exc:
        if not is_refused_by_server(exc):
            keep_side_effects(db, reason=type(exc).__name__)
        raise


# Use the test database even for sessions created outside FastAPI dependency overrides.
SQLALCHEMY_DATABASE_URL = create_database_url(unittest=os.environ.get('TEST_ENV') == 'true')
async_engine = create_database_async_engine(SQLALCHEMY_DATABASE_URL)
async_db_session = create_database_async_session(async_engine)
