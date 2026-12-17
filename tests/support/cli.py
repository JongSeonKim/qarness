import os

from typing import TYPE_CHECKING

from backend.core.conf import settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


def cli_environment(sessions: async_sessionmaker[AsyncSession]) -> dict[str, str]:
    """Point a product CLI subprocess to the isolated test database and instance."""
    return os.environ | {
        'TEST_ENV': 'false',
        'DATABASE_NAME': str(sessions.kw['bind'].url.database),
        'INSTANCE_ID': settings.INSTANCE_ID,
    }
