import asyncio
import os
import sys

from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest

from sqlalchemy import select, text

from backend.app.system.model import Audit
from backend.app.user.model import Account, AccountRole, AgentProfile, RolePermission
from backend.core import registrar
from backend.scripts.migrate_local import migrate
from tests.support.database import engine_for

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_CLI = Path(sys.executable).with_name('qarness')
_PASSWORD = b'Fixture line 7!\n'


async def _run_cli(
    sessions: async_sessionmaker[AsyncSession],
    *args: str,
    password: bytes = _PASSWORD,
) -> tuple[int | None, bytes]:
    bound = sessions.kw['bind']
    env = os.environ | {
        'TEST_ENV': 'false',
        'DATABASE_NAME': str(bound.url.database),
        'INSTANCE_ID': registrar.settings.INSTANCE_ID,
    }
    process = await asyncio.create_subprocess_exec(
        _CLI,
        *args,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        async with asyncio.timeout(15):
            output, _ = await process.communicate(password)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return process.returncode, output


async def test_empty_installation_and_concurrent_cli(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Move a real empty stack to ready after exactly one CLI command commits."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        assert (await client.get('/ready')).json() == {'state': 'admin_required'}
        assert '관리자 계정이 없습니다' in (await client.get('/admin/users')).text
        assert (
            await _run_cli(
                isolated_db, 'users', 'create', '--role', 'admin', '--email', 'owner@example.org', password=b''
            )
        )[0] == 2
        responses = await asyncio.gather(
            *(
                _run_cli(isolated_db, 'users', 'create', '--role', 'admin', '--email', email)
                for email in ('OWNER@example.org', 'other@example.org')
            )
        )
        assert {status for status, _ in responses} == {0, 3}
        assert all(_PASSWORD.strip() not in output for _, output in responses)
        assert (await client.get('/ready')).json() == {'state': 'ready'}
        assert (await client.get('/api')).status_code == 404

    async with isolated_db() as db:
        account = (await db.scalars(select(Account))).one()
        assert account.email_norm in {'owner@example.org', 'other@example.org'}
        assert account.password_hash and account.password_hash.startswith('$argon2id$')
        assert account.status == 'active' and not account.must_change_password
        role = (await db.scalars(select(AccountRole))).one()
        assert (role.account_id, role.role) == (account.id, 'admin')
        profiles = (await db.scalars(select(AgentProfile))).all()
        assert {p.kind for p in profiles} == {'tc_default', 'review_default'}
        assert len({p.id for p in profiles}) == 2
        assert all((p.owner_id, p.model, p.revision) == (account.id, None, 0) for p in profiles)
        audit = (await db.scalars(select(Audit))).one()
        assert (audit.event, audit.source, audit.subject_id) == ('first_admin_created', 'server_cli', account.id)
        assert audit.actor_id is None and not audit.details
        grants = {(role, code) for role, code in await db.execute(select(RolePermission.role, RolePermission.code))}
        assert grants == {
            ('admin', 'console.project.manage'),
            ('admin', 'console.user.manage'),
            ('admin', 'console.system.read'),
            ('admin', 'console.qa.read'),
            ('admin', 'console.qa.write'),
            ('user', 'console.qa.read'),
            ('user', 'console.qa.write'),
        }


async def test_failed_audit_rolls_back_admin_creation(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Keep the installation empty if its admin creation audit write cannot commit."""
    async with isolated_db.begin() as db:
        await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'first_admin_created')"))

    status, _ = await _run_cli(isolated_db, 'users', 'create', '--role', 'admin', '--email', 'owner@example.org')
    assert status == 1
    async with isolated_db() as db:
        assert not (await db.scalars(select(Account))).all()
        assert not (await db.scalars(select(AgentProfile))).all()


async def test_local_migration_binds_instance_on_fresh_database(empty_db: str) -> None:
    """Apply baseline 0001 and confirm a restart preserves the installation."""
    engine = engine_for(empty_db)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
            await connection.run_sync(migrate)
            assert await connection.scalar(text('SELECT instance_id FROM installation')) == 'qarness-web-ci'
            assert await connection.scalar(text('SELECT version_num FROM alembic_version')) == '0001'
            assert await connection.scalar(text('SELECT count(*) FROM account')) == 0
    finally:
        await engine.dispose()


async def test_readiness_rejects_another_instance_or_missing_bucket(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject an instance mismatch and fail readiness if the evidence bucket is missing."""
    from backend.core.installation import EntryState, read_entry_state

    with monkeypatch.context() as settings:
        settings.setattr(registrar.settings, 'INSTANCE_ID', 'another-ci-instance')
        assert await read_entry_state() == EntryState.UNAVAILABLE
        status, _ = await _run_cli(isolated_db, 'users', 'create', '--role', 'admin', '--email', 'owner@example.org')
        assert status == 1

    monkeypatch.setattr(registrar.settings, 'S3_BUCKET', 'qarness-web-ci-missing-bucket')
    assert await read_entry_state() == EntryState.UNAVAILABLE
