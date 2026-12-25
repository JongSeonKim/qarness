import asyncio
import os
import pty
import select as io_select
import sys

from contextlib import AsyncExitStack, asynccontextmanager
from itertools import starmap
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

import httpx
import pytest

from argon2 import extract_parameters
from sqlalchemy import select, text

from backend.app.system.model import Audit
from backend.app.user.model import Account, AccountRole, AgentProfile, RolePermission
from backend.core import registrar
from backend.scripts.migrate_local import migrate
from tests.support.cli import cli_environment
from tests.support.console_accounts import client_for_console
from tests.support.database import engine_for

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_CLI = Path(sys.executable).with_name('qarness')
_PASSWORD = b'aB3dE5fG7hJ9kL2\n'


async def _run_cli(
    sessions: async_sessionmaker[AsyncSession],
    *args: str,
    password: bytes = _PASSWORD,
    extra_env: dict[str, str] | None = None,
) -> tuple[int | None, bytes]:
    process = await asyncio.create_subprocess_exec(
        _CLI,
        *args,
        env=cli_environment(sessions) | (extra_env or {}),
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


@asynccontextmanager
async def _start_tty_cli(
    sessions: async_sessionmaker[AsyncSession], email: str
) -> AsyncGenerator[tuple[asyncio.subprocess.Process, int]]:
    master, slave = pty.openpty()
    try:
        process = await asyncio.create_subprocess_exec(
            _CLI,
            'users',
            'create',
            '--role',
            'admin',
            '--email',
            email,
            env=cli_environment(sessions),
            # A terminal enables getpass while the pipe lets asyncio read each prompt.
            stdin=slave,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            yield process, master
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    finally:
        os.close(slave)
        os.close(master)


async def _wait_for_cli_confirmation(process: asyncio.subprocess.Process, terminal: int) -> bytes:
    assert process.stdout is not None
    try:
        output = await process.stdout.readuntil(b'Password: ')
        os.write(terminal, _PASSWORD)
        return output + await process.stdout.readuntil(b'Confirm password: ')
    except asyncio.IncompleteReadError:
        pytest.fail(f'CLI {process.pid} closed its output before the password confirmation prompt')


async def _wait_for_instance_waiters(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with asyncio.timeout(4), sessions() as observer:
        while True:
            await observer.execute(text('SELECT pg_stat_clear_snapshot()'))
            waiting = await observer.scalar(
                text(
                    'SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() '
                    "AND wait_event_type = 'Lock' AND query LIKE 'SELECT instance.%FOR UPDATE'"
                )
            )
            if waiting == 2:
                return
            await asyncio.sleep(0.02)


def _read_tty_prompt(master: int, output: bytearray, prompt: bytes) -> None:
    deadline = monotonic() + 5
    while prompt not in output:
        remaining = max(deadline - monotonic(), 0)
        if not io_select.select([master], [], [], remaining)[0]:
            raise TimeoutError(f'CLI did not display {prompt!r}')
        output.extend(os.read(master, 4096))


async def test_first_admin_uses_hidden_tty_prompt(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Create the first admin through a real terminal without echoing either password input."""
    master, slave = pty.openpty()
    output = bytearray()
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            _CLI,
            'users',
            'create',
            '--role',
            'admin',
            '--email',
            'owner@example.org',
            env=cli_environment(isolated_db),
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
        await asyncio.to_thread(_read_tty_prompt, master, output, b'Password: ')
        os.write(master, _PASSWORD)
        await asyncio.to_thread(_read_tty_prompt, master, output, b'Confirm password: ')
        os.write(master, _PASSWORD)
        await asyncio.to_thread(_read_tty_prompt, master, output, b'First administrator created.')
        async with asyncio.timeout(5):
            assert await process.wait() == 0
    finally:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        os.close(slave)
        os.close(master)

    assert _PASSWORD.strip() not in output
    async with isolated_db() as db:
        assert (await db.scalars(select(Account.email_norm))).one() == 'owner@example.org'


@pytest.mark.parametrize(
    ('args', 'password', 'extra_env'),
    [
        pytest.param(('--role', 'user'), _PASSWORD, {}, id='non-admin-role'),
        pytest.param(('--password', 'synthetic-argv-value'), b'', {}, id='password-argument'),
        pytest.param((), b'', {'INITIAL_ADMIN_PASSWORD': 'Synthetic env 7!'}, id='password-environment'),
        pytest.param(('--email', 'invalid-email'), _PASSWORD, {}, id='invalid-email'),
        pytest.param((), b'Ab1!\n', {}, id='short-password'),
        pytest.param((), b'12345678\n', {}, id='missing-letter'),
        pytest.param((), b'Invalid word!\n', {}, id='missing-digit'),
        pytest.param((), b'Fixture 7!' + b'x' * 1024 + b'\n', {}, id='overlong-password'),
    ],
)
async def test_first_admin_rejects_invalid_inputs_without_echo(
    isolated_db: async_sessionmaker[AsyncSession],
    args: tuple[str, ...],
    password: bytes,
    extra_env: dict[str, str],
) -> None:
    """Reject unsupported credential sources and invalid input before creating an account."""
    status, output = await _run_cli(
        isolated_db,
        'users',
        'create',
        '--role',
        'admin',
        '--email',
        'owner@example.org',
        *args,
        password=password,
        extra_env=extra_env,
    )
    assert status == 2
    assert b'synthetic-argv-value' not in output
    assert b'Synthetic env 7!' not in output
    if password:
        assert password.strip() not in output
    async with isolated_db() as db:
        assert await db.scalar(select(Account.id)) is None


async def test_empty_instance_and_concurrent_cli(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Move a real empty stack to ready after exactly one CLI command commits."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        assert (await client.get('/ready')).json() == {'state': 'admin_required'}
        assert '관리자 계정이 없습니다' in (await client.get('/admin/users')).text
        async with AsyncExitStack() as stack:
            async with isolated_db.begin() as blocker:
                await blocker.execute(text('SELECT singleton FROM instance FOR UPDATE'))
                cli_deadline = asyncio.get_running_loop().time() + 15
                try:
                    async with asyncio.timeout_at(cli_deadline):
                        contenders = [
                            await stack.enter_async_context(_start_tty_cli(isolated_db, email))
                            for email in ('OWNER@example.org', 'other@example.org')
                        ]
                        prompts = await asyncio.gather(*starmap(_wait_for_cli_confirmation, contenders))
                except TimeoutError:
                    pytest.fail('CLI startup timed out before both password confirmation prompts appeared')

                # Both commands are ready to accept confirmation and proceed to the database lock.
                for _, terminal in contenders:
                    os.write(terminal, _PASSWORD)
                async with asyncio.timeout_at(cli_deadline):
                    await _wait_for_instance_waiters(isolated_db)
            async with asyncio.timeout_at(cli_deadline):
                responses = await asyncio.gather(*(process.communicate() for process, _ in contenders))
            # The terminal receives no output from the CLI, so any readable data is input echo.
            assert not io_select.select([terminal for _, terminal in contenders], [], [], 0)[0]
        assert {process.returncode for process, _ in contenders} == {0, 3}
        assert all(
            _PASSWORD.strip() not in prompt + output for prompt, (output, _) in zip(prompts, responses, strict=True)
        )
        assert (await client.get('/ready')).json() == {'state': 'ready'}
        assert (await client.get('/api')).status_code == 404

    async with isolated_db() as db:
        account = (await db.scalars(select(Account))).one()
        assert account.email_norm in {'owner@example.org', 'other@example.org'}
        assert account.password_hash and account.password_hash.startswith('$argon2id$')
        params = extract_parameters(account.password_hash)
        assert (params.memory_cost, params.time_cost, params.parallelism) == (19456, 2, 1)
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


@pytest.mark.fresh_db
async def test_failed_audit_rolls_back_admin_creation(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Keep the instance empty if its admin creation audit write cannot commit."""
    async with isolated_db.begin() as db:
        await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'first_admin_created')"))

    status, _ = await _run_cli(isolated_db, 'users', 'create', '--role', 'admin', '--email', 'owner@example.org')
    assert status == 1
    async with isolated_db() as db:
        assert not (await db.scalars(select(Account))).all()
        assert not (await db.scalars(select(AgentProfile))).all()


async def test_local_migration_binds_instance_on_fresh_database(empty_db: str) -> None:
    """Apply baseline 0001 and confirm a restart preserves the instance."""
    engine = engine_for(empty_db)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
            await connection.run_sync(migrate)
            assert await connection.scalar(text('SELECT instance_id FROM instance')) == 'qarness-web-ci'
            assert await connection.scalar(text('SELECT version_num FROM alembic_version')) == '0001'
            assert await connection.scalar(text('SELECT count(*) FROM account')) == 0
    finally:
        await engine.dispose()


async def test_readiness_rejects_another_instance_or_missing_bucket(
    isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject an instance mismatch and fail readiness if the evidence bucket is missing."""
    with monkeypatch.context() as settings:
        settings.setattr(registrar.settings, 'INSTANCE_ID', 'another-ci-instance')
        async with client_for_console() as client:
            assert (await client.get('/ready')).status_code == 503
        status, _ = await _run_cli(isolated_db, 'users', 'create', '--role', 'admin', '--email', 'owner@example.org')
        assert status == 1

    monkeypatch.setattr(registrar.settings, 'S3_BUCKET', 'qarness-web-ci-missing-bucket')
    async with client_for_console() as client:
        assert (await client.get('/ready')).status_code == 503


@pytest.mark.fresh_db
@pytest.mark.parametrize(('role', 'permission'), [('agent', 'console.qa.read'), ('user', 'console.user.manage')])
async def test_readiness_rejects_excess_seed_grants(
    role: str, permission: str, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Reject unauthorized role grants even when an active administrator exists."""
    status, _ = await _run_cli(isolated_db, 'users', 'create', '--role', 'admin', '--email', 'owner@example.org')
    assert status == 0
    async with isolated_db.begin() as db:
        db.add(RolePermission(role=role, code=permission))

    async with client_for_console() as client:
        assert (await client.get('/ready')).status_code == 503
        async with isolated_db.begin() as db:
            await db.delete(await db.get_one(RolePermission, (role, permission)))
        ready = await client.get('/ready')
        assert ready.status_code == 200
        assert ready.json() == {'state': 'ready'}
