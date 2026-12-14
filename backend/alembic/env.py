"""Alembic 실행 환경.

초기화 명령(`backend.scripts.init_stack`)은 잠금과 트랜잭션을 쥔 연결을 `config.attributes['connection']`으로
넘긴다. 그 밖의 실행(개발자가 `alembic -c backend/alembic.ini ...`)은 설정의 DB에 새로 연결한다.
"""

import asyncio

from typing import TYPE_CHECKING

from alembic import context

from backend.app.models import metadata
from backend.core.conf import get_settings
from backend.database.db import create_engine

if TYPE_CHECKING:
    from sqlalchemy import Connection


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_with_new_connection() -> None:
    engine = create_engine(get_settings(), pooled=False)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
            await connection.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit('오프라인 SQL 생성은 지원하지 않습니다')

given = context.config.attributes.get('connection')
if given is not None:
    _run(given)
else:
    asyncio.run(_run_with_new_connection())
