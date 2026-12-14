import uuid

from typing import TYPE_CHECKING

import asyncpg
import pytest

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from backend.app.user.domain import credentials
from backend.core.registrar import create_app
from backend.middleware.setup_gate import SETUP_API
from backend.scripts.init_stack import Outcome, init_stack
from tests import stack

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path

    from fastapi import FastAPI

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


@pytest.fixture
async def pending(settings: Settings, tmp_path: Path) -> str:
    """설정을 마치기 전의 설치 행과 시험용 비밀을 준비한다."""
    secret = tmp_path / 'setup_secret'
    stack.new_setup_secret(secret)
    assert await init_stack(settings, secret_file=secret) is Outcome.installed
    return secret.read_text().strip()


@pytest.fixture
async def auth_app(settings: Settings, pending: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FastAPI]:
    """설정 API로 관리자를 만든 뒤 로그인 경로가 열려 있는 앱을 제공한다."""
    hasher = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=64),))
    monkeypatch.setattr(credentials, '_password_hash', hasher)
    monkeypatch.setattr(credentials, '_dummy_password_hash', hasher.hash('dummy-test-value'))
    app = create_app(settings.model_copy(update={'PUBLIC_ORIGIN': stack.CONSOLE_ORIGIN}))
    async with app.router.lifespan_context(app), stack.console_client(app) as client:
        response = await client.post(
            SETUP_API, json={'setupSecret': pending, 'email': stack.OWNER_EMAIL, 'password': stack.OWNER_PASSWORD}
        )
        assert response.status_code == 201
        yield app
