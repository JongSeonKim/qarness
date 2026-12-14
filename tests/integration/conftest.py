import uuid

from typing import TYPE_CHECKING

import asyncpg
import pytest

from tests import stack

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path

    from backend.core.conf import Settings


async def _admin() -> asyncpg.Connection:
    return await asyncpg.connect(
        host=stack.DB_HOST,
        port=stack.DB_PORT,
        user=stack.DB_USER,
        password=stack.DB_PASSWORD,
        database=stack.DB_ADMIN_DATABASE,
    )


@pytest.fixture
async def database() -> AsyncIterator[str]:
    """시험마다 새 빈 DB를 만들고 끝나면 지운다."""
    name = f'qw_t_{uuid.uuid4().hex[:16]}'
    admin = await _admin()
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
        yield name
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    finally:
        await admin.close()


@pytest.fixture
async def pg(database: str) -> AsyncIterator[asyncpg.Connection]:
    """시험 DB에 직접 붙는 연결. 앱을 거치지 않고 상태를 만들거나 확인한다."""
    conn = await asyncpg.connect(
        host=stack.DB_HOST, port=stack.DB_PORT, user=stack.DB_USER, password=stack.DB_PASSWORD, database=database
    )
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
def instance_id() -> uuid.UUID:
    """시험마다 새 인스턴스 ID."""
    return uuid.uuid4()


@pytest.fixture
def settings_for(tmp_path: Path, database: str, instance_id: uuid.UUID) -> Callable[..., Settings]:
    """시험 DB를 가리키는 설정을 만든다. 인자로 instance_id, 버킷, 포트, S3 신원을 바꿀 수 있다."""

    def make(**overrides: object) -> Settings:
        options: dict[str, object] = {'database': database, 'instance_id': instance_id, **overrides}
        return stack.make_settings(tmp_path / f'secrets-{uuid.uuid4().hex[:8]}', **options)  # pyright: ignore[reportArgumentType]

    return make


@pytest.fixture
def settings(settings_for: Callable[..., Settings]) -> Settings:
    """시험 DB와 CI 스택을 가리키는 기본 설정."""
    return settings_for()


async def close_installation(pg: asyncpg.Connection) -> uuid.UUID:
    """첫 관리자를 만든 것처럼 설치를 닫는다(PR-04의 설정 API가 할 일을 DB로 흉내 낸다)."""
    admin_id = await pg.fetchval(
        "INSERT INTO account (kind, email_norm, password_hash) VALUES ('human', 'owner@example.com', 'x') RETURNING id"
    )
    assert isinstance(admin_id, uuid.UUID)
    await pg.execute(
        "UPDATE installation SET state = 'closed', setup_digest = NULL, admin_id = $1, completed_at = now()", admin_id
    )
    return admin_id
