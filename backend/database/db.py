"""PostgreSQL 연결(SQLAlchemy asyncio + asyncpg)."""

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

if TYPE_CHECKING:
    from backend.core.conf import Settings


def create_engine(settings: Settings, *, pooled: bool = True) -> AsyncEngine:
    """설정의 DB에 붙는 엔진. 세션 시간대는 UTC로 고정한다.

    `pooled=False`는 한 번 쓰고 끝내는 명령(초기화 등)을 위한 것으로, 연결을 남기지 않는다.
    """
    url = settings.database_url()
    connect_args = {
        'server_settings': {'timezone': 'UTC', 'application_name': 'qarness-web'},
        'timeout': settings.DATABASE_CONNECT_TIMEOUT_SECONDS,
    }
    if not pooled:
        return create_async_engine(url, hide_parameters=True, poolclass=NullPool, connect_args=connect_args)
    return create_async_engine(
        url,
        hide_parameters=True,
        pool_size=settings.DATABASE_POOL_SIZE,
        max_overflow=settings.DATABASE_MAX_OVERFLOW,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, class_=AsyncSession, autoflush=False, expire_on_commit=False)


class Database:
    """API 프로세스가 쓰는 엔진과 세션 공장. 앱 수명 동안 하나만 둔다."""

    def __init__(self, settings: Settings) -> None:
        self.engine = create_engine(settings)
        self.sessions = create_session_factory(self.engine)

    async def dispose(self) -> None:
        await self.engine.dispose()
