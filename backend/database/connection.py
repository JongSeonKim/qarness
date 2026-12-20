import ssl

from typing import TYPE_CHECKING

from sqlalchemy import event

if TYPE_CHECKING:
    from pathlib import Path

    from asyncpg import Connection
    from sqlalchemy.engine import AdaptedConnection
    from sqlalchemy.ext.asyncio import AsyncEngine

PREVIEW_SCHEMA = 'qarness_preview'
PREVIEW_APP_ROLE = 'qarness_preview_app'


def verified_database_tls(ca_file: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=ca_file)
    return context


def database_connect_args(ca_file: Path | None) -> dict[str, dict[str, str] | ssl.SSLContext]:
    args: dict[str, dict[str, str] | ssl.SSLContext] = {'server_settings': {'timezone': 'UTC'}}
    if ca_file is not None:
        # An explicit context makes asyncpg require TLS and verify the hostname.
        args['ssl'] = verified_database_tls(ca_file)
    return args


async def configure_database_session(connection: Connection, schema: str) -> None:
    await connection.execute(
        """
        SELECT pg_catalog.set_config('search_path', pg_catalog.quote_ident($1), false),
               pg_catalog.set_config('TimeZone', 'UTC', false)
        """,
        schema,
    )


def configure_database_schema(engine: AsyncEngine, schema: str) -> AsyncEngine:
    if schema != 'public':
        # Apply it through SQL so it also works through a session pooler. Run
        # before dialect initialization so reflection sees the correct schema.
        @event.listens_for(engine.sync_engine, 'connect', insert=True)
        def set_search_path(connection: AdaptedConnection, _record: object) -> None:
            connection.run_async(lambda driver: configure_database_session(driver, schema))

    return engine
