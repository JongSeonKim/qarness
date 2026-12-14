"""Alembic 이력 위치와 실행. 초기화 명령과 `/ready`가 같은 이력을 본다."""

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy import Connection
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

SCRIPT_LOCATION = Path(__file__).resolve().parent.parent / 'alembic'
VERSION_TABLE = 'alembic_version'


def alembic_config() -> Config:
    config = Config()
    config.set_main_option('script_location', str(SCRIPT_LOCATION))
    return config


@cache
def _scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


def head_revision() -> str:
    head = _scripts().get_current_head()
    if head is None:
        raise RuntimeError('Alembic 이력에 head가 없습니다')
    return head


def known_revisions() -> frozenset[str]:
    return frozenset(script.revision for script in _scripts().walk_revisions())


def _upgrade(connection: Connection) -> None:
    config = alembic_config()
    config.attributes['connection'] = connection
    command.upgrade(config, 'head')


async def upgrade_to_head(connection: AsyncConnection) -> None:
    """열린 트랜잭션 안에서 head까지 올린다. 커밋은 호출한 쪽이 한다."""
    await connection.run_sync(_upgrade)


async def current_revisions(session: AsyncSession) -> list[str]:
    """`alembic_version`의 revision 목록. 테이블이 없으면 빈 목록이다."""
    exists = await session.scalar(text('SELECT to_regclass(:name) IS NOT NULL'), {'name': VERSION_TABLE})
    if not exists:
        return []
    return list((await session.scalars(text(f'SELECT version_num FROM {VERSION_TABLE}'))).all())
