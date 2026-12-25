import asyncio
import os
import pty
import re
import sys

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import select, text, update

from backend.app.catalog.model import Project
from backend.app.system.model import Audit
from backend.app.user.model import Account, AccountRole, WebSession
from backend.app.user.service import accounts, add_human, passwords
from backend.app.user.service.sessions import issue_session
from backend.common.http import COOKIE_NAME
from tests.support.console_accounts import (
    ADMIN_EMAIL,
    API,
    NEW_PASSWORD,
    ORIGIN_HEADER,
    PASSWORD,
    USER_EMAIL,
    actor_headers,
    assert_contract_error,
    client_for_console,
    console_app,
    create_member,
    issue_session_headers,
    log_in,
    session_cookie,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'sessions.yaml').read_text(encoding='utf-8')
)


async def _session_case(db: AsyncSession, state: str) -> tuple[UUID, str]:
    now = datetime.now(UTC)
    account_id = await add_human(
        db,
        email=USER_EMAIL,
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
    async with client_for_console() as client:
        response = await client.get(f'{API}/me', headers=session_cookie(token))
    if code is not None:
        assert_contract_error(response, status, code)
    else:
        assert response.status_code == status == 200
        assert response.headers['cache-control'] == 'no-store'
        assert response.json() == {
            'id': str(account_id),
            'email': USER_EMAIL,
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

    headers = session_cookie(token) | (ORIGIN_HEADER if origin else {'Origin': 'https://another.example.org'})
    if tab != 'missing':
        headers['X-QA-User'] = str(account_id if tab == 'match' else administrator)
    async with client_for_console() as client:
        response = await client.delete(f'{API}/session', headers=headers)
    if code is not None:
        assert_contract_error(response, status, code)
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


@pytest.mark.parametrize(('state', 'tab', 'permitted', 'status', 'code'), _VECTORS['tab_reads'])
async def test_tab_account_read_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    state: str,
    tab: str,
    *,
    permitted: bool,
    status: int,
    code: str | None,
) -> None:
    """Refuse a read for another tab account after the session check and before the permission check."""
    async with isolated_db.begin() as db:
        account_id, token = await _session_case(db, state)

    headers = session_cookie(token)
    if tab != 'missing':
        headers['X-QA-User'] = str(account_id if tab == 'match' else administrator)
    path = '/projects' if permitted else '/users'
    async with client_for_console() as client:
        response = await client.get(f'{API}{path}', headers=headers)
    if code is not None:
        assert_contract_error(response, status, code)
    else:
        assert response.status_code == status == 200
    if state == 'full':
        async with isolated_db() as db:
            session = (await db.scalars(select(WebSession).where(WebSession.account_id == account_id))).one()
            assert session.revoked_at is None


async def test_every_console_read_refuses_another_tab_account(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Every published console read ends the other tab's session, even when its target does not exist."""
    headers = await issue_session_headers(isolated_db, administrator)
    headers['X-QA-User'] = str(uuid4())
    with console_app() as app:
        paths = [path for path, item in app.openapi()['paths'].items() if path.startswith(f'{API}/') and 'get' in item]
    assert paths
    async with client_for_console() as client:
        for path in paths:
            response = await client.get(re.sub(r'\{[^}]+\}', str(uuid4()), path), headers=headers)
            assert (path, response.status_code) == (path, 401)
            assert_contract_error(response, 401, 'SESSION_EXPIRED')


async def test_existing_password_length_boundary(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Reject 1025 code points and accept a stored 1024-character password for both endpoints."""
    legacy_password = 'Old1!' + '\U00020000' * 1019
    hashed = await passwords.hash_password(legacy_password)
    async with isolated_db.begin() as db:
        user_id = await add_human(db, email=USER_EMAIL, hashed_password=hashed, role='user')

    async with client_for_console() as client:
        overlong = legacy_password + 'z'
        assert_contract_error(await log_in(client, USER_EMAIL, overlong), 422, 'INVALID_PAYLOAD')
        login = await log_in(client, USER_EMAIL, legacy_password)
        assert login.status_code == 200
        assert login.json() == {'userId': str(user_id), 'mustChangePassword': False}

        headers = actor_headers(user_id)
        rejected = await client.put(
            f'{API}/me/password',
            headers=headers,
            json={'currentPassword': overlong, 'newPassword': NEW_PASSWORD},
        )
        assert_contract_error(rejected, 422, 'INVALID_PAYLOAD')
        changed = await client.put(
            f'{API}/me/password',
            headers=headers,
            json={'currentPassword': legacy_password, 'newPassword': NEW_PASSWORD},
        )
        assert changed.status_code == 204


async def test_logout_replay_revokes_only_the_selected_session(administrator: UUID) -> None:
    """Allow logout replay without disturbing another active session of the same account."""
    async with client_for_console() as current, client_for_console() as other:
        first = await log_in(current, ADMIN_EMAIL, PASSWORD)
        assert first.status_code == 200
        token = first.cookies[COOKIE_NAME]
        assert (await log_in(other, ADMIN_EMAIL, PASSWORD)).status_code == 200
        for _ in range(2):
            response = await current.delete(
                f'{API}/session', headers=actor_headers(administrator) | session_cookie(token)
            )
            assert response.status_code == 204
        assert (await other.get(f'{API}/me')).json()['id'] == str(administrator)
        assert_contract_error(await current.get(f'{API}/me', headers=session_cookie(token)), 401, 'SESSION_EXPIRED')


async def test_one_time_password_login_change_and_admin_reset(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Consume a temporary credential once, upgrade it and revoke the old full session on reset."""
    async with client_for_console() as admin, client_for_console() as first, client_for_console() as second:
        login = await log_in(admin, ADMIN_EMAIL.upper(), PASSWORD)
        assert login.status_code == 200
        assert {'HttpOnly', 'Secure', 'Path=/', 'SameSite=strict'} <= set(login.headers['set-cookie'].split('; '))
        assert 'Domain=' not in login.headers['set-cookie']
        me = await admin.get(f'{API}/me')
        assert me.json()['adminCounts'] == {'activeAdminCount': 1}

        issued = await create_member(admin, administrator)
        user_id, temporary = issued['userId'], issued['temporaryPassword']
        roster = await admin.get(f'{API}/users')
        assert temporary not in roster.text
        assert len(roster.json()) == 2

        results = await asyncio.gather(log_in(first, USER_EMAIL, temporary), log_in(second, USER_EMAIL, temporary))
        assert sorted(response.status_code for response in results) == [200, 401]
        winner, loser = (first, second) if results[0].status_code == 200 else (second, first)
        winning = results[0] if results[0].status_code == 200 else results[1]
        losing = results[1] if results[0].status_code == 200 else results[0]
        assert_contract_error(losing, 401, 'INVALID_CREDENTIALS')
        async with isolated_db() as db:
            for response, expected in (
                (login, {'actorRole': 'admin'}),
                (winning, {'actorRole': 'user'}),
                (losing, {}),
            ):
                audit_row = await db.scalar(
                    select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id']))
                )
                assert audit_row is not None and audit_row.details == expected
        token = winner.cookies[COOKIE_NAME]
        assert_contract_error(await winner.get(f'{API}/me'), 403, 'PASSWORD_CHANGE_REQUIRED')
        assert_contract_error(await winner.get(f'{API}/me/daemon'), 403, 'PASSWORD_CHANGE_REQUIRED')
        assert_contract_error(await winner.get(f'{API}/users'), 403, 'PASSWORD_CHANGE_REQUIRED')
        assert_contract_error(
            await winner.put(
                f'{API}/me/password', headers=actor_headers(user_id), json={'newPassword': NEW_PASSWORD * 100}
            ),
            422,
            'INVALID_PAYLOAD',
        )
        changed = await winner.put(
            f'{API}/me/password', headers=actor_headers(user_id), json={'newPassword': NEW_PASSWORD}
        )
        assert changed.status_code == 204
        assert_contract_error(await loser.get(f'{API}/me', headers=session_cookie(token)), 401, 'SESSION_EXPIRED')
        assert (await winner.get(f'{API}/me')).json()['id'] == user_id

        endpoint = f'{API}/users/{user_id}/temporary-password'
        assert_contract_error(
            await admin.post(endpoint, headers=actor_headers(administrator), json={'expectedVersion': 1}),
            409,
            'STALE_REVISION',
        )
        reset = await admin.post(endpoint, headers=actor_headers(administrator), json={'expectedVersion': 2})
        assert reset.status_code == 200
        assert reset.json()['version'] == 3
        assert_contract_error(await winner.get(f'{API}/me'), 401, 'SESSION_EXPIRED')
        assert_contract_error(await log_in(loser, USER_EMAIL, NEW_PASSWORD), 401, 'INVALID_CREDENTIALS')
        assert (await log_in(loser, USER_EMAIL, reset.json()['temporaryPassword'])).json()['mustChangePassword']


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
    async with client_for_console() as admin, client_for_console() as member:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator, project_ids=[str(second), str(first)])
        assert (await log_in(member, USER_EMAIL, issued['temporaryPassword'])).status_code == 200
        user_id = issued['userId']
        assert (
            await member.put(f'{API}/me/password', headers=actor_headers(user_id), json={'newPassword': NEW_PASSWORD})
        ).status_code == 204
        assigned = await member.get(f'{API}/me')
        assert assigned.json()['accessibleProjects'] == [
            {'id': str(first), 'key': 'AA', 'name': '검사'},
            {'id': str(second), 'key': 'BB', 'name': '검사'},
        ]
        async with isolated_db.begin() as db:
            await db.execute(update(AccountRole).where(AccountRole.account_id == UUID(user_id)).values(role='admin'))
        updated = await member.get(f'{API}/me')
        assert updated.json()['accessibleProjects'] == []
        assert updated.json()['adminCounts'] == {'activeAdminCount': 2}


async def test_login_limit_is_shared_by_normalized_email(administrator: UUID) -> None:
    """Enforce a rolling email limit across separate clients and keep issuing no session on rejection."""
    async with client_for_console() as first, client_for_console() as second:
        for attempt in range(5):
            client = first if attempt % 2 else second
            assert_contract_error(
                await log_in(client, ADMIN_EMAIL.upper() if attempt % 2 else ADMIN_EMAIL, 'wrong'),
                401,
                'INVALID_CREDENTIALS',
            )
        limited = await log_in(second, ADMIN_EMAIL, PASSWORD)
        assert_contract_error(limited, 429, 'RATE_LIMITED')
        assert 1 <= int(limited.headers['retry-after']) <= 600


def _reset_cli_args(sessions: async_sessionmaker[AsyncSession]) -> tuple[list[str], dict[str, str]]:
    return (
        [str(Path(sys.executable).with_name('qarness')), 'users', 'reset-password', '--email', ADMIN_EMAIL],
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
    async with client_for_console() as old, client_for_console() as new:
        assert (await log_in(old, ADMIN_EMAIL, PASSWORD)).status_code == 200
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
        assert (await old.get(f'{API}/me')).status_code == 200

        code, output, stderr = await _reset_in_terminal(isolated_db)
        assert code == 0
        temporary = output.strip().decode('ascii')
        assert re.fullmatch(r'[A-HJ-NP-Za-km-z2-9_-]{16}', temporary)
        assert output.splitlines() == [temporary.encode('ascii')]
        assert temporary.encode('ascii') not in stderr
        assert (await old.get('/ready')).json() == {'state': 'ready'}
        assert_contract_error(await old.get(f'{API}/me'), 401, 'SESSION_EXPIRED')
        assert_contract_error(await log_in(old, ADMIN_EMAIL, PASSWORD), 401, 'INVALID_CREDENTIALS')
        assert (await log_in(new, ADMIN_EMAIL, temporary)).json()['mustChangePassword']
        assert_contract_error(await new.get(f'{API}/users'), 403, 'PASSWORD_CHANGE_REQUIRED')
        assert (
            await new.put(
                f'{API}/me/password', headers=actor_headers(administrator), json={'newPassword': NEW_PASSWORD}
            )
        ).status_code == 204
        assert (await new.get(f'{API}/users')).status_code == 200
    async with isolated_db() as db:
        resets = (await db.scalars(select(Audit).where(Audit.event == 'password_reset_cli'))).all()
        assert {row.reason_code for row in resets} == {'TTY_REQUIRED', 'LOCK_BUSY', None}
        assert all(row.actor_id is None and row.source == 'server_cli' and not row.details for row in resets)


@pytest.mark.parametrize('by_email', [False, True], ids=['by_id', 'by_email'])
async def test_account_lock_admits_referencing_rows_and_holds_off_writers(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], *, by_email: bool
) -> None:
    """Hold a person's row without making another transaction's foreign key check wait."""
    async with isolated_db.begin() as holder:
        if by_email:
            await accounts.find_human(holder, ADMIN_EMAIL, lock=True)
        else:
            await accounts.lock_accounts(holder, [administrator])
        async with isolated_db.begin() as other:
            await other.execute(text("SET LOCAL lock_timeout = '2s'"))
            issue_session(other, await other.get_one(Account, administrator), now=datetime.now(UTC))
            await other.flush()
        with pytest.raises(accounts.AccountLockBusyError):
            async with isolated_db.begin() as writer:
                await accounts.lock_accounts(writer, [administrator], nowait=True)


@pytest.mark.parametrize(('remaining', 'status'), [(1, 200), (0, 401)])
async def test_temporary_login_expiry_boundary(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    remaining: int,
    status: int,
) -> None:
    """Cap the restricted cookie at temporary password expiry and reject at the exact deadline."""
    from backend.app.console.service import account_sessions as service

    async with client_for_console() as admin, client_for_console() as member:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator)
        now = datetime.now(UTC)
        async with isolated_db.begin() as db:
            target = await db.get_one(Account, UUID(issued['userId']))
            target.temporary_password_expires_at = now + timedelta(seconds=remaining)
        monkeypatch.setattr(service, 'now_utc', lambda: now)
        login = await log_in(member, USER_EMAIL, issued['temporaryPassword'])
        assert login.status_code == status
        if status == 200:
            assert 'Max-Age=1' in login.headers['set-cookie']
        else:
            assert_contract_error(login, status, 'TEMPORARY_PASSWORD_EXPIRED')


@pytest.mark.fresh_db
async def test_reset_does_not_commit_without_audit(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep the original temporary password and version when the reset audit cannot commit."""
    async with client_for_console() as admin, client_for_console() as member:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator)
        async with isolated_db.begin() as db:
            await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'password_reset_admin')"))
        response = await admin.post(
            f'{API}/users/{issued["userId"]}/temporary-password',
            headers=actor_headers(administrator),
            json={'expectedVersion': 1},
        )
        assert_contract_error(response, 503, 'UNAVAILABLE')
        assert (await log_in(member, USER_EMAIL, issued['temporaryPassword'])).json()['mustChangePassword']
    async with isolated_db() as db:
        assert (await db.get_one(Account, UUID(issued['userId']))).session_epoch == 1
