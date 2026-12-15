import asyncio
import os

from typing import TYPE_CHECKING

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend.database.base import Base
from backend.database.db import create_database_url

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

# Import each feature's model modules here when they are added.
target_metadata = Base.metadata
database_url = context.config.attributes.get('database_url') or create_database_url(
    unittest=os.environ.get('TEST_ENV') == 'true'
)


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, compare_type=True, compare_server_default=True
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(
        database_url, poolclass=NullPool, hide_parameters=True, connect_args={'server_settings': {'timezone': 'UTC'}}
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        url=database_url, target_metadata=target_metadata, literal_binds=True, dialect_opts={'paramstyle': 'named'}
    )
    with context.begin_transaction():
        context.run_migrations()
elif (connection := context.config.attributes.get('connection')) is not None:
    run_migrations(connection)
else:
    asyncio.run(run_async_migrations())
