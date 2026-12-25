import asyncio
import os

from typing import TYPE_CHECKING

from alembic import context
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

# These imports register the feature metadata for Alembic autogeneration.
from backend.app.catalog import model as catalog_models  # ruff:ignore[unused-import]
from backend.app.console.model import changes as change_models  # ruff:ignore[unused-import]
from backend.app.console.model import inbox as inbox_models  # ruff:ignore[unused-import]
from backend.app.console.model import workload as workload_models  # ruff:ignore[unused-import]
from backend.app.execution.model import dispatch as dispatch_models  # ruff:ignore[unused-import]
from backend.app.execution.model import results as result_models  # ruff:ignore[unused-import]
from backend.app.execution.model import rounds as round_models  # ruff:ignore[unused-import]
from backend.app.execution.model import runs as run_models  # ruff:ignore[unused-import]
from backend.app.guide import model as guide_models  # ruff:ignore[unused-import]
from backend.app.proposal import model as proposal_models  # ruff:ignore[unused-import]
from backend.app.review.model import attempts as review_attempt_models  # ruff:ignore[unused-import]
from backend.app.system import model as system_models  # ruff:ignore[unused-import]
from backend.app.user import model as user_models  # ruff:ignore[unused-import]
from backend.core.conf import settings
from backend.database.base import Base
from backend.database.connection import configure_database_schema, database_connect_args
from backend.database.db import create_database_url

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

target_metadata = Base.metadata
database_url = context.config.attributes.get('database_url') or create_database_url(
    unittest=os.environ.get('TEST_ENV') == 'true'
)


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, compare_type=True, compare_server_default=True
    )
    with context.begin_transaction():
        if (
            settings.DATABASE_SCHEMA != 'public'
            and connection.scalar(text('SELECT pg_catalog.current_schema()')) != settings.DATABASE_SCHEMA
        ):
            raise RuntimeError('Migration connection does not use DATABASE_SCHEMA')
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(
        database_url,
        poolclass=NullPool,
        hide_parameters=True,
        connect_args=database_connect_args(settings.DATABASE_SSL_CA_FILE),
    )
    configure_database_schema(engine, settings.DATABASE_SCHEMA)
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
        if settings.DATABASE_SCHEMA != 'public':
            schema = context.get_context().dialect.identifier_preparer.quote_identifier(settings.DATABASE_SCHEMA)
            context.execute(f'SET search_path TO {schema}')
        context.run_migrations()
elif (connection := context.config.attributes.get('connection')) is not None:
    run_migrations(connection)
else:
    asyncio.run(run_async_migrations())
