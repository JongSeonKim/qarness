"""초기화 명령(init_stack)을 실제 PostgreSQL에 실행해 본다."""

import hashlib
import uuid

from typing import TYPE_CHECKING

import asyncpg
import pytest

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext

from backend.app.models import metadata
from backend.database.db import create_engine
from backend.database.migrations import alembic_config
from backend.scripts.init_stack import (
    ExitCode,
    ForeignDatabaseError,
    InstanceMismatchError,
    Outcome,
    ReplaceRefusedError,
    SecretFileInvalidError,
    init_stack,
)
from tests import stack
from tests.integration.conftest import close_installation

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sqlalchemy import Connection

    from backend.core.conf import Settings

pytestmark = pytest.mark.integration


async def _tables(pg: asyncpg.Connection) -> list[str]:
    return list(
        await pg.fetchval(
            "SELECT coalesce(array_agg(table_name::text ORDER BY table_name), '{}') FROM information_schema.tables "
            "WHERE table_schema = 'public'"
        )
        or []
    )


async def _installation(pg: asyncpg.Connection) -> asyncpg.Record:
    row = await pg.fetchrow('SELECT instance_id, state, setup_digest FROM installation')
    assert row is not None
    return row


async def test_empty_db_is_initialized_with_digest_only(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path
) -> None:
    """빈 DB에 스키마·시드·pending 설치 행이 생기고 비밀은 SHA-256 digest로만 남는다. 재실행해도 digest는 그대로다."""
    secret_file = tmp_path / 'setup_secret'
    raw = stack.new_setup_secret(secret_file)

    assert await init_stack(settings, secret_file=secret_file) is Outcome.installed

    row = await _installation(pg)
    assert (row['instance_id'], row['state'], row['setup_digest']) == (
        settings.INSTANCE_ID,
        'pending',
        hashlib.sha256(raw).digest(),
    )
    assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'setup.secret_installed'") == 1
    secret_text = secret_file.read_text().strip()
    assert await pg.fetchval('SELECT count(*) FROM audit WHERE strpos(metadata::text, $1) > 0', secret_text) == 0
    assert await pg.fetchval('SELECT count(*) FROM role_permission') == 7
    assert await pg.fetchval('SELECT count(*) FROM account') == 0

    stack.new_setup_secret(other := tmp_path / 'other_secret')
    assert await init_stack(settings, secret_file=other) is Outcome.pending
    assert (await _installation(pg))['setup_digest'] == hashlib.sha256(raw).digest()
    assert await pg.fetchval('SELECT count(*) FROM audit') == 1


@pytest.mark.parametrize(
    'schema',
    [
        # 옛 스택을 흉내 낸 DB: 남의 Alembic revision과 `user` 테이블
        [
            'CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)',
            "INSERT INTO alembic_version VALUES ('95f3d8610a24')",
            'CREATE TABLE "user" (id bigserial PRIMARY KEY, email text)',
        ],
        # Alembic 이력 없이 테이블만 있는 DB
        ['CREATE TABLE "user" (id bigserial PRIMARY KEY, email text)'],
    ],
)
async def test_foreign_database_aborts_without_writing(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path, schema: list[str]
) -> None:
    """다른 스택이나 알 수 없는 DB면 실패 코드로 중단하고 테이블과 revision을 하나도 바꾸지 않는다."""
    for statement in schema:
        await pg.execute(statement)
    before = await _tables(pg)
    revisions = await pg.fetch('SELECT * FROM alembic_version') if 'alembic_version' in before else []
    stack.new_setup_secret(secret_file := tmp_path / 'setup_secret')

    with pytest.raises(ForeignDatabaseError) as raised:
        await init_stack(settings, secret_file=secret_file)

    assert raised.value.exit_code == ExitCode.foreign_database
    assert await _tables(pg) == before
    if revisions:
        assert await pg.fetch('SELECT * FROM alembic_version') == revisions


@pytest.mark.parametrize(
    'content',
    [
        None,  # 파일 없음
        '',
        'too-short',
        'A' * 42 + '=',  # 패딩
        'A' * 42 + 'B',  # 32바이트의 정규 표현이 아님(남는 비트)
        'A' * 44,
    ],
)
async def test_invalid_setup_secret_writes_nothing(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path, content: str | None
) -> None:
    """첫 초기화에 비밀 파일이 없거나 형식이 틀리면 실패 코드로 끝나고, 스키마까지 모두 되돌려 아무것도 남지 않는다."""
    secret_file = tmp_path / 'setup_secret'
    if content is not None:
        secret_file.write_text(content)

    with pytest.raises(SecretFileInvalidError) as raised:
        await init_stack(settings, secret_file=secret_file)

    assert raised.value.exit_code == ExitCode.secret_file
    assert await _tables(pg) == []


async def test_instance_mismatch_aborts(
    settings_for: Callable[..., Settings], pg: asyncpg.Connection, tmp_path: Path
) -> None:
    """설치 행의 instance_id와 설정이 다르면 중단하고 설치 행을 바꾸지 않는다."""
    stack.new_setup_secret(secret_file := tmp_path / 'setup_secret')
    first = settings_for()
    await init_stack(first, secret_file=secret_file)
    before = await _installation(pg)

    with pytest.raises(InstanceMismatchError) as raised:
        await init_stack(settings_for(instance_id=uuid.uuid4()), secret_file=secret_file)

    assert raised.value.exit_code == ExitCode.instance_mismatch
    assert await _installation(pg) == before


async def test_secret_replacement_only_while_pending_without_accounts(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path
) -> None:
    """비밀 교체는 pending이고 계정이 0건일 때만 되고 감사가 남는다. 계정이 생기거나 설정을 마치면 거절한다."""
    stack.new_setup_secret(first := tmp_path / 'first')
    await init_stack(settings, secret_file=first)
    replacement = stack.new_setup_secret(second := tmp_path / 'second')

    assert await init_stack(settings, secret_file=second, replace=True) is Outcome.replaced
    assert (await _installation(pg))['setup_digest'] == hashlib.sha256(replacement).digest()
    assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'setup.secret_replaced'") == 1

    await pg.execute("INSERT INTO account (kind, email_norm) VALUES ('human', 'someone@example.com')")
    stack.new_setup_secret(third := tmp_path / 'third')
    with pytest.raises(ReplaceRefusedError) as raised:
        await init_stack(settings, secret_file=third, replace=True)
    assert raised.value.exit_code == ExitCode.replace_refused
    assert (await _installation(pg))['setup_digest'] == hashlib.sha256(replacement).digest()

    await pg.execute('DELETE FROM account')
    await close_installation(pg)
    with pytest.raises(ReplaceRefusedError):
        await init_stack(settings, secret_file=third, replace=True)
    assert await pg.fetchval("SELECT count(*) FROM audit WHERE event = 'setup.secret_replaced'") == 1


async def test_closed_installation_never_reopens(settings: Settings, pg: asyncpg.Connection, tmp_path: Path) -> None:
    """설정을 마친 뒤에는 새 비밀로 다시 초기화해도 closed이고, DB도 pending 전환·삭제·비우기를 거절한다."""
    stack.new_setup_secret(secret_file := tmp_path / 'setup_secret')
    await init_stack(settings, secret_file=secret_file)
    await close_installation(pg)

    stack.new_setup_secret(fresh := tmp_path / 'fresh')
    assert await init_stack(settings, secret_file=fresh) is Outcome.closed
    assert (await _installation(pg))[1:] == ('closed', None)

    for statement in [
        "UPDATE installation SET state = 'pending', setup_digest = sha256('x'), admin_id = NULL, completed_at = NULL",
        "UPDATE installation SET state = 'pending'",
        'DELETE FROM installation',
        'TRUNCATE installation CASCADE',
    ]:
        with pytest.raises(asyncpg.RestrictViolationError):
            await pg.execute(statement)
    with pytest.raises(asyncpg.CheckViolationError):
        await pg.execute('UPDATE installation SET setup_digest = sha256($1::bytea)', b'x')
    assert (await _installation(pg))[1:] == ('closed', None)


async def test_audit_is_append_only(settings: Settings, pg: asyncpg.Connection, tmp_path: Path) -> None:
    """감사 행은 고치거나 지울 수 없다."""
    stack.new_setup_secret(secret_file := tmp_path / 'setup_secret')
    await init_stack(settings, secret_file=secret_file)

    for statement in ["UPDATE audit SET event = 'x'", 'DELETE FROM audit', 'TRUNCATE audit']:
        with pytest.raises(asyncpg.RestrictViolationError):
            await pg.execute(statement)


async def test_migration_matches_models(settings: Settings, tmp_path: Path) -> None:
    """최신 마이그레이션이 만든 스키마와 모델 등록부 사이에 차이가 없다."""
    stack.new_setup_secret(secret_file := tmp_path / 'setup_secret')
    await init_stack(settings, secret_file=secret_file)

    def diff(connection: Connection) -> list[object]:
        context = MigrationContext.configure(connection, opts={'compare_type': True})
        return list(compare_metadata(context, metadata))

    engine = create_engine(settings, pooled=False)
    try:
        async with engine.connect() as connection:
            assert await connection.run_sync(diff) == []
    finally:
        await engine.dispose()


async def test_upgrade_existing_0001(settings: Settings, pg: asyncpg.Connection, tmp_path: Path) -> None:
    """0001이 설치된 DB를 올려도 폐쇄 상태와 관리자가 보존된다."""

    def upgrade_to_0001(connection: Connection) -> None:
        config = alembic_config()
        config.attributes['connection'] = connection
        command.upgrade(config, '0001')

    engine = create_engine(settings, pooled=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(upgrade_to_0001)
    finally:
        await engine.dispose()

    secret = tmp_path / 'unused_setup_secret'
    raw = stack.new_setup_secret(secret)
    await pg.execute(
        "INSERT INTO installation (instance_id, state, setup_digest) VALUES ($1, 'pending', $2)",
        settings.INSTANCE_ID,
        hashlib.sha256(raw).digest(),
    )
    admin_id = await close_installation(pg)
    assert await init_stack(settings, secret_file=secret) is Outcome.closed
    assert await pg.fetchval('SELECT version_num FROM alembic_version') == '0002'
    assert await pg.fetchval('SELECT admin_id FROM installation') == admin_id
    assert await pg.fetchval('SELECT count(*) FROM account') == 1
    assert await pg.fetchval('SELECT count(*) FROM project') == 0
