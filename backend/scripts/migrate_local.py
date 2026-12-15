import asyncio
import hashlib
import sys

from typing import TYPE_CHECKING

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import MetaData, Table, inspect, text
from sqlalchemy.schema import SetTableComment

from backend.core.path_conf import ALEMBIC_VERSION_DIR, PROJECT_ROOT
from backend.database.db import async_engine

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection


class LocalDatabaseResetError(RuntimeError):
    """The local database cannot reuse the current baseline."""


def needs_install(*, empty: bool, installed_digest: str | None, baseline_digest: str) -> bool:
    if empty:
        return True
    if installed_digest != baseline_digest:
        msg = (
            'Local database baseline 0001 is missing or differs from the current file. '
            'To recreate the local database and S3 volumes, run:\n'
            'docker compose -p qarness-web-local -f deploy/compose.local.yml down -v && '
            'docker compose -p qarness-web-local -f deploy/compose.local.yml up -d --build --wait'
        )
        raise LocalDatabaseResetError(msg)
    return False


def migrate(connection: Connection) -> None:
    baseline_digest = hashlib.sha256((ALEMBIC_VERSION_DIR / '0001_baseline.py').read_bytes()).hexdigest()
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('qarness-web-local baseline'))"))
    heads = MigrationContext.configure(connection).get_current_heads()
    installed_digest = None
    if heads == ('0001',):
        installed_digest = connection.scalar(text("SELECT obj_description('alembic_version'::regclass, 'pg_class')"))
    empty = not heads and not inspect(connection).get_table_names()
    if not needs_install(empty=empty, installed_digest=installed_digest, baseline_digest=baseline_digest):
        return

    config = Config(toml_file=PROJECT_ROOT / 'pyproject.toml', attributes={'connection': connection})
    command.upgrade(config, 'head')
    connection.execute(SetTableComment(Table('alembic_version', MetaData(), comment=baseline_digest)))


async def migrate_local() -> None:
    try:
        # Install the baseline and store its digest in the same transaction.
        async with async_engine.begin() as connection:
            await connection.run_sync(migrate)
    finally:
        await async_engine.dispose()


def main() -> int:
    try:
        asyncio.run(migrate_local())
    except LocalDatabaseResetError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
