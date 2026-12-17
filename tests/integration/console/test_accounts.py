import asyncio
import os
import pty
import re
import secrets
import sys

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

import httpx
import pytest
import yaml

from pydantic import SecretStr
from sqlalchemy import select, text, update

from backend.app.catalog.model import Project
from backend.app.console.api.v1.accounts.security import COOKIE_NAME
from backend.app.system.model import Audit
from backend.app.user.model import Account, AccountRole, WebSession
from backend.app.user.service import add_human, prepare_account
from backend.app.user.service.passwords import TEMPORARY_ALPHABET
from backend.app.user.service.sessions import issue_session
from backend.common.response.contract_error import ContractError
from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_BASE = 'https://qarness.example.org'
_ORIGIN = {'Origin': _BASE}
_API = '/api/v1/console'
_ADMIN = 'owner@example.org'
_USER = 'member@example.org'
_PASSWORD = 'Fixture input 7!'
_NEW = 'Fixture replacement 9!'
_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'e05_sessions.yaml').read_text(encoding='utf-8')
)


@pytest.fixture
async def administrator(isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch) -> UUID:
    """Install one active administrator and use a dedicated signing key for this test."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'PUBLIC_ORIGIN', _BASE)
    monkeypatch.setattr(registrar.settings, 'JWT_SIGNING_KEY', SecretStr(secrets.token_urlsafe(48)))
    monkeypatch.setattr(registrar.settings, 'JWT_PREVIOUS_SIGNING_KEY', None)
    email, hashed = prepare_account(_ADMIN, _PASSWORD)
    async with isolated_db.begin() as db:
        return await add_human(db, email=email, hashed_password=hashed, role='admin')


@asynccontextmanager
async def _client() -> AsyncGenerator[httpx.AsyncClient]:
    app = registrar.register_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=_BASE) as client:
        yield client


def _error(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status
    assert ContractError.model_validate(response.json()).code == code
    assert response.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in response.headers


async def _login(client: httpx.AsyncClient, email: str, password: str) -> httpx.Response:
    return await client.post(f'{_API}/login', headers=_ORIGIN, json={'email': email, 'password': password})


def _actor(account_id: UUID | str) -> dict[str, str]:
    return {**_ORIGIN, 'X-QA-User': str(account_id)}


def _session(token: str) -> dict[str, str]:
    return {'Cookie': f'{COOKIE_NAME}={token}'}


async def _create(client: httpx.AsyncClient, administrator: UUID, *, project_ids: list[str] | None = None) -> dict:
    response = await client.post(
        f'{_API}/users',
        headers=_actor(administrator),
        json={'email': _USER, 'projectIds': project_ids or []},
    )
    assert response.status_code == 201
    assert response.headers['cache-control'] == 'no-store'
    payload = response.json()
    assert len(payload['temporaryPassword']) == 16
    assert set(payload['temporaryPassword']) <= set(TEMPORARY_ALPHABET)
    return payload


async def _session_case(db: AsyncSession, state: str) -> tuple[UUID, str]:
    now = datetime.now(UTC)
    account_id = await add_human(
        db,
        email=_USER,
        hashed_password='fixture-unused-password-hash',
        role='user',
        temporary_until=now + timedelta(minutes=20) if state == 'password_change' else None,
    )
    account = await db.get_one(Account, account_id)
    session = issue_session(db, account, now=now - timedelta(days=40) if state == 'expired' else now)
    await db.flush()
    if state == 'disabled':
        account.status = 'disabled'
    if state == 'revoked':
        await db.execute(update(WebSession).where(WebSession.account_id == account_id).values(revoked_at=now))
    return account_id, session.token if state != 'none' else ''


@pytest.mark.parametrize(('state', 'status', 'code'), _VECTORS['me_access'])
async def test_me_requires_active_full_session(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], state: str, status: int, code: str | None
) -> None:
    """Restore identity only in a current, active and unrestricted human session."""
    async with isolated_db.begin() as db:
        account_id, token = await _session_case(db, state)
    async with _client() as client:
        response = await client.get(f'{_API}/me', headers=_session(token))
    if code is not None:
        _error(response, status, code)
    else:
        assert response.status_code == status == 200
        assert response.headers['cache-control'] == 'no-store'
        assert response.json() == {
            'id': str(account_id),
            'email': _USER,
            'role': 'user',
            'isAdmin': False,
            'allProjectsAccess': False,
            'accessibleProjects': [],
            'adminCounts': None,
        }


@pytest.mark.parametrize(('state', 'origin', 'tab', 'status', 'code', 'revokes', 'clears'), _VECTORS['logout'])
async def test_logout_contract_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    state: str,
    *,
    origin: bool,
    tab: str,
    status: int,
    code: str | None,
    revokes: int,
    clears: bool,
) -> None:
    """Apply the origin and tab rules and clear or revoke exactly what the logout contract permits."""
    async with isolated_db.begin() as db:
        account_id, token = await _session_case(db, state)

    headers = _session(token) | (_ORIGIN if origin else {'Origin': 'https://another.example.org'})
    if tab != 'missing':
        headers['X-QA-User'] = str(account_id if tab == 'match' else administrator)
    async with _client() as client:
        response = await client.delete(f'{_API}/session', headers=headers)
    if code is not None:
        _error(response, status, code)
    else:
        assert response.status_code == status == 204
        assert response.content == b''
        assert response.headers['cache-control'] == 'no-store'
    cookie = response.headers.get('set-cookie', '')
    assert ('Max-Age=0' in cookie) == clears

    async with isolated_db() as db:
        session = (await db.scalars(select(WebSession).where(WebSession.account_id == account_id))).one()
        assert int(session.revoked_at is not None) == revokes + int(state == 'revoked')
        assert (await db.get_one(Account, account_id)).session_epoch == 1


async def test_logout_replay_revokes_only_the_selected_session(administrator: UUID) -> None:
    """Allow logout replay without disturbing another active session of the same account."""
    async with _client() as current, _client() as other:
        first = await _login(current, _ADMIN, _PASSWORD)
        assert first.status_code == 200
        token = first.cookies[COOKIE_NAME]
        assert (await _login(other, _ADMIN, _PASSWORD)).status_code == 200
        for _ in range(2):
            response = await current.delete(f'{_API}/session', headers=_actor(administrator) | _session(token))
            assert response.status_code == 204
        assert (await other.get(f'{_API}/me')).json()['id'] == str(administrator)
        _error(await current.get(f'{_API}/me', headers=_session(token)), 401, 'SESSION_EXPIRED')


async def test_one_time_password_login_change_and_admin_reset(administrator: UUID) -> None:
    """Consume a temporary credential once, upgrade it and revoke the old full session on reset."""
    async with _client() as admin, _client() as first, _client() as second:
        login = await _login(admin, _ADMIN.upper(), _PASSWORD)
        assert login.status_code == 200
        assert {'HttpOnly', 'Secure', 'Path=/', 'SameSite=strict'} <= set(login.headers['set-cookie'].split('; '))
        assert 'Domain=' not in login.headers['set-cookie']
        me = await admin.get(f'{_API}/me')
        assert me.json()['adminCounts'] == {'activeAdminCount': 1}

        issued = await _create(admin, administrator)
        user_id, temporary = issued['userId'], issued['temporaryPassword']
        roster = await admin.get(f'{_API}/users')
        assert temporary not in roster.text
        assert len(roster.json()) == 2

        results = await asyncio.gather(_login(first, _USER, temporary), _login(second, _USER, temporary))
        assert sorted(response.status_code for response in results) == [200, 401]
        winner, loser = (first, second) if results[0].status_code == 200 else (second, first)
        _error(results[1] if winner is first else results[0], 401, 'INVALID_CREDENTIALS')
        token = winner.cookies[COOKIE_NAME]
        _error(await winner.get(f'{_API}/me'), 403, 'PASSWORD_CHANGE_REQUIRED')
        _error(await winner.get(f'{_API}/me/daemon'), 403, 'PASSWORD_CHANGE_REQUIRED')
        _error(await winner.get(f'{_API}/users'), 403, 'PASSWORD_CHANGE_REQUIRED')
        _error(
            await winner.put(f'{_API}/me/password', headers=_actor(user_id), json={'newPassword': _NEW * 100}),
            422,
            'INVALID_PAYLOAD',
        )
        changed = await winner.put(f'{_API}/me/password', headers=_actor(user_id), json={'newPassword': _NEW})
        assert changed.status_code == 204
        _error(await loser.get(f'{_API}/me', headers=_session(token)), 401, 'SESSION_EXPIRED')
        assert (await winner.get(f'{_API}/me')).json()['id'] == user_id

        endpoint = f'{_API}/users/{user_id}/temporary-password'
        _error(
            await admin.post(endpoint, headers=_actor(administrator), json={'expectedVersion': 1}),
            409,
            'STALE_REVISION',
        )
        reset = await admin.post(endpoint, headers=_actor(administrator), json={'expectedVersion': 2})
        assert reset.status_code == 200
        assert reset.json()['version'] == 3
        _error(await winner.get(f'{_API}/me'), 401, 'SESSION_EXPIRED')
        _error(await _login(loser, _USER, _NEW), 401, 'INVALID_CREDENTIALS')
        assert (await _login(loser, _USER, reset.json()['temporaryPassword'])).json()['mustChangePassword']


async def test_me_projects_use_live_roles_and_assignments(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Return only assigned active projects, sorted by display name and ID, and refresh the role on each request."""
    first = UUID('77777777-7777-4777-8777-777777777777')
    second = UUID('88888888-8888-4888-8888-888888888888')
    async with isolated_db.begin() as db:
        db.add_all([
            Project(id=second, project_key='BB', name='검사'),
            Project(id=first, project_key='AA', name='검사'),
            Project(id=UUID('99999999-9999-4999-8999-999999999999'), project_key='CC', name='검증'),
        ])
    async with _client() as admin, _client() as member:
        assert (await _login(admin, _ADMIN, _PASSWORD)).status_code == 200
        issued = await _create(admin, administrator, project_ids=[str(second), str(first)])
        assert (await _login(member, _USER, issued['temporaryPassword'])).status_code == 200
        user_id = issued['userId']
        assert (
            await member.put(f'{_API}/me/password', headers=_actor(user_id), json={'newPassword': _NEW})
        ).status_code == 204
        assigned = await member.get(f'{_API}/me')
        assert assigned.json()['accessibleProjects'] == [
            {'id': str(first), 'key': 'AA', 'name': '검사'},
            {'id': str(second), 'key': 'BB', 'name': '검사'},
        ]
        async with isolated_db.begin() as db:
            await db.execute(update(AccountRole).where(AccountRole.account_id == UUID(user_id)).values(role='admin'))
        updated = await member.get(f'{_API}/me')
        assert updated.json()['accessibleProjects'] == []
        assert updated.json()['adminCounts'] == {'activeAdminCount': 2}


async def test_legacy_cookie_and_key_cannot_authenticate(administrator: UUID) -> None:
    """Reject synthetic 58010 credentials once installation has reached ready."""
    async with _client() as client:
        legacy_cookies = f'qarness_access={secrets.token_urlsafe(24)}; qarness_refresh={secrets.token_urlsafe(24)}'
        _error(await client.get(f'{_API}/me', headers={'Cookie': legacy_cookies}), 401, 'SESSION_EXPIRED')
        _error(
            await client.post(
                '/api/v1/author/tools/guide_get', headers={'Authorization': f'Bearer {secrets.token_urlsafe(24)}'}
            ),
            401,
            'SESSION_EXPIRED',
        )


async def test_login_limit_is_shared_by_normalized_email(administrator: UUID) -> None:
    """Enforce a rolling email limit across separate clients and keep issuing no session on rejection."""
    async with _client() as first, _client() as second:
        for attempt in range(5):
            client = first if attempt % 2 else second
            _error(await _login(client, _ADMIN.upper() if attempt % 2 else _ADMIN, 'wrong'), 401, 'INVALID_CREDENTIALS')
        limited = await _login(second, _ADMIN, _PASSWORD)
        _error(limited, 429, 'RATE_LIMITED')
        assert 1 <= int(limited.headers['retry-after']) <= 600


def _reset_cli_args(sessions: async_sessionmaker[AsyncSession]) -> tuple[list[str], dict[str, str]]:
    return (
        [str(Path(sys.executable).with_name('qarness')), 'users', 'reset-password', '--email', _ADMIN],
        os.environ | {'TEST_ENV': 'false', 'DATABASE_NAME': str(sessions.kw['bind'].url.database)},
    )


async def _reset_in_terminal(sessions: async_sessionmaker[AsyncSession]) -> tuple[int | None, bytes, bytes]:
    args, env = _reset_cli_args(sessions)
    master, slave = pty.openpty()
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            *args, env=env, stdout=slave, stderr=asyncio.subprocess.PIPE, start_new_session=True
        )
        async with asyncio.timeout(12):
            _, stderr = await process.communicate()
        return process.returncode, os.read(master, 512) if process.returncode == 0 else b'', stderr
    finally:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        os.close(slave)
        os.close(master)


async def test_cli_reset_of_last_admin_revokes_session_and_requires_private_terminal(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Refuse redirected output and an occupied row, then recover the last admin from a real TTY."""
    async with _client() as old, _client() as new:
        assert (await _login(old, _ADMIN, _PASSWORD)).status_code == 200
        args, env = _reset_cli_args(isolated_db)
        process = await asyncio.create_subprocess_exec(
            *args, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        async with asyncio.timeout(12):
            output, stderr = await process.communicate()
        assert process.returncode == 6 and not output
        assert b'TTY_REQUIRED' in stderr

        async with isolated_db.begin() as blocker:
            await blocker.execute(select(Account.id).where(Account.id == administrator).with_for_update())
            code, output, stderr = await _reset_in_terminal(isolated_db)
            assert code == 5 and not output
            assert b'LOCK_BUSY' in stderr
        assert (await old.get(f'{_API}/me')).status_code == 200

        code, output, stderr = await _reset_in_terminal(isolated_db)
        assert code == 0
        temporary = output.strip().decode('ascii')
        assert re.fullmatch(r'[A-HJ-NP-Za-km-z2-9_-]{16}', temporary)
        assert output.splitlines() == [temporary.encode('ascii')]
        assert temporary.encode('ascii') not in stderr
        assert (await old.get('/ready')).json() == {'state': 'ready'}
        _error(await old.get(f'{_API}/me'), 401, 'SESSION_EXPIRED')
        _error(await _login(old, _ADMIN, _PASSWORD), 401, 'INVALID_CREDENTIALS')
        assert (await _login(new, _ADMIN, temporary)).json()['mustChangePassword']
        _error(await new.get(f'{_API}/users'), 403, 'PASSWORD_CHANGE_REQUIRED')
        assert (
            await new.put(f'{_API}/me/password', headers=_actor(administrator), json={'newPassword': _NEW})
        ).status_code == 204
        assert (await new.get(f'{_API}/users')).status_code == 200
    async with isolated_db() as db:
        resets = (await db.scalars(select(Audit).where(Audit.event == 'password_reset_cli'))).all()
        assert {row.reason_code for row in resets} == {'TTY_REQUIRED', 'LOCK_BUSY', None}
        assert all(row.actor_id is None and row.source == 'server_cli' and not row.details for row in resets)


@pytest.mark.parametrize(('remaining', 'status'), [(1, 200), (0, 401)])
async def test_temporary_login_expiry_boundary(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    remaining: int,
    status: int,
) -> None:
    """Cap the restricted cookie at temporary password expiry and reject at the exact deadline."""
    from backend.app.console import service

    async with _client() as admin, _client() as member:
        assert (await _login(admin, _ADMIN, _PASSWORD)).status_code == 200
        issued = await _create(admin, administrator)
        now = datetime.now(UTC)
        async with isolated_db.begin() as db:
            target = await db.get_one(Account, UUID(issued['userId']))
            target.temporary_password_expires_at = now + timedelta(seconds=remaining)
        monkeypatch.setattr(service, 'now_utc', lambda: now)
        login = await _login(member, _USER, issued['temporaryPassword'])
        assert login.status_code == status
        if status == 200:
            assert 'Max-Age=1' in login.headers['set-cookie']
        else:
            _error(login, status, 'TEMPORARY_PASSWORD_EXPIRED')


async def test_reset_does_not_commit_without_audit(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep the original temporary password and version when the reset audit cannot commit."""
    async with _client() as admin, _client() as member:
        assert (await _login(admin, _ADMIN, _PASSWORD)).status_code == 200
        issued = await _create(admin, administrator)
        async with isolated_db.begin() as db:
            await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'password_reset_admin')"))
        response = await admin.post(
            f'{_API}/users/{issued["userId"]}/temporary-password',
            headers=_actor(administrator),
            json={'expectedVersion': 1},
        )
        _error(response, 503, 'UNAVAILABLE')
        assert (await _login(member, _USER, issued['temporaryPassword'])).json()['mustChangePassword']
    async with isolated_db() as db:
        assert (await db.get_one(Account, UUID(issued['userId']))).session_epoch == 1
