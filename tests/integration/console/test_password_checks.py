"""Password checks run between two short transactions, so other requests can commit while a hash is computed."""

import asyncio

from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Event
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from anyio import from_thread
from sqlalchemy import event, func, select

from backend.app.console.service import account_sessions
from backend.app.system.model import Audit
from backend.app.user.model import Account, LoginFailure, WebSession
from backend.app.user.service import passwords, prepare_account
from backend.app.user.service.accounts import reset_temporary
from backend.app.user.service.sessions import end_sessions
from tests.support.console_accounts import (
    ADMIN_EMAIL,
    API,
    NEW_PASSWORD,
    PASSWORD,
    USER_EMAIL,
    actor_headers,
    assert_contract_error,
    client_for_console,
    create_member,
    issue_session_headers,
    log_in,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from pwdlib import PasswordHash
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from sqlalchemy.pool import QueuePool

pytestmark = pytest.mark.integration


@dataclass
class _HashProbe:
    """Record how many pooled connections are in use each time Argon2 runs."""

    hasher: PasswordHash
    pool: QueuePool
    in_use: list[int] = field(default_factory=list)

    def hash(self, password: str) -> str:
        self.in_use.append(self.pool.checkedout())
        return self.hasher.hash(password)

    def verify(self, password: str, encoded: str) -> bool:
        self.in_use.append(self.pool.checkedout())
        return self.hasher.verify(password, encoded)


async def _failures(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as db:
        return await db.scalar(select(func.count()).select_from(LoginFailure)) or 0


def _run_after_check(
    monkeypatch: pytest.MonkeyPatch,
    sessions: async_sessionmaker[AsyncSession],
    action: Callable[[], Awaitable[None]],
) -> None:
    """Run the action once, after the first password check has its answer and before the request uses it."""
    original = account_sessions.verify_password

    async def verify_then_act(password: str, encoded: str | None) -> bool:
        matched = await original(password, encoded)
        monkeypatch.setattr(account_sessions, 'verify_password', original)
        # An open transaction would block the action on its locks and hang the test.
        assert sessions.kw['bind'].pool.checkedout() == 0
        await action()
        return matched

    monkeypatch.setattr(account_sessions, 'verify_password', verify_then_act)


async def test_hashing_holds_no_database_connection(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Return the connection, and with it every lock, before each hash of a login, change or issue."""
    probe = _HashProbe(passwords.password_hash, isolated_db.kw['bind'].pool)
    monkeypatch.setattr(passwords, 'password_hash', probe)

    async def hashes(request: Awaitable[httpx.Response], status: int) -> int:
        probe.in_use.clear()
        assert (await request).status_code == status
        assert set(probe.in_use) == {0}
        return len(probe.in_use)

    async with client_for_console() as admin, client_for_console() as member:
        assert await hashes(log_in(admin, 'nobody@example.org', PASSWORD), 401) == 1
        assert await hashes(log_in(admin, ADMIN_EMAIL, NEW_PASSWORD), 401) == 1
        assert await hashes(log_in(admin, ADMIN_EMAIL, PASSWORD), 200) == 1

        probe.in_use.clear()
        issued = await create_member(admin, administrator)
        assert probe.in_use == [0]
        endpoint = f'{API}/users/{issued["userId"]}/temporary-password'
        reissue = admin.post(endpoint, headers=actor_headers(administrator), json={'expectedVersion': 1})
        assert await hashes(reissue, 200) == 1

        change = {'currentPassword': PASSWORD, 'newPassword': NEW_PASSWORD}
        own_change = admin.put(f'{API}/me/password', headers=actor_headers(administrator), json=change)
        assert await hashes(own_change, 204) == 3

        reissued = await admin.post(endpoint, headers=actor_headers(administrator), json={'expectedVersion': 2})
        assert (await log_in(member, USER_EMAIL, reissued.json()['temporaryPassword'])).status_code == 200
        first_change = member.put(
            f'{API}/me/password', headers=actor_headers(issued['userId']), json={'newPassword': NEW_PASSWORD}
        )
        assert await hashes(first_change, 204) == 2


async def test_cancelled_login_leaves_the_hash_queue_without_holding_a_connection(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wait outside the database pool and let a later login use the released hash slot."""
    started = asyncio.Event()
    release = Event()
    verify = passwords.password_hash.verify

    def hold_hash(password: str, encoded: str) -> bool:
        from_thread.run_sync(started.set)
        assert release.wait(10)
        return verify(password, encoded)

    monkeypatch.setattr(passwords.password_hash, 'verify', hold_hash)
    async with client_for_console() as client, asyncio.timeout(10), asyncio.TaskGroup() as requests:
        first = requests.create_task(log_in(client, ADMIN_EMAIL, PASSWORD))
        try:
            await started.wait()
            waiting = requests.create_task(log_in(client, ADMIN_EMAIL, PASSWORD))
            while not passwords._hash_slots.statistics().tasks_waiting:
                assert not waiting.done()
                await asyncio.sleep(0.001)
            assert isolated_db.kw['bind'].pool.checkedout() == 0
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        finally:
            release.set()
        assert (await first).status_code == 200
        assert (await log_in(client, ADMIN_EMAIL, PASSWORD)).status_code == 200


@pytest.mark.parametrize(('shared', 'limit'), [('email', 5), ('ip', 30)])
async def test_concurrent_failures_stay_within_the_limit(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    shared: str,
    limit: int,
) -> None:
    """Refuse the attempts beyond the limit while the earlier ones are still being checked."""
    excess = 3
    checked = 0
    refused = asyncio.Event()

    async def fail_when_released(_password: str, _encoded: str | None) -> bool:
        nonlocal checked
        checked += 1
        await refused.wait()
        return False

    monkeypatch.setattr(account_sessions, 'verify_password', fail_when_released)
    async with client_for_console() as client, asyncio.timeout(10), asyncio.TaskGroup() as requests:
        attempts = {
            requests.create_task(
                log_in(client, ADMIN_EMAIL if shared == 'email' else f'person{number}@example.org', 'wrong')
            )
            for number in range(limit + excess)
        }
        early: list[httpx.Response] = []
        for finished in asyncio.as_completed(attempts):
            early.append(await finished)
            if len(early) == excess:
                break
        assert checked <= limit
        refused.set()
        responses = await asyncio.gather(*attempts)

    for response in early:
        assert_contract_error(response, 429, 'RATE_LIMITED')
    assert sorted(response.status_code for response in responses) == [401] * limit + [429] * excess
    assert checked == limit
    assert await _failures(isolated_db) == limit


async def test_only_failed_checks_count_toward_the_limit(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Give the place back after a login, and after a change whose current password was right."""
    async with client_for_console() as client:
        for _ in range(6):
            assert (await log_in(client, ADMIN_EMAIL, PASSWORD)).status_code == 200
        reused = await client.put(
            f'{API}/me/password',
            headers=actor_headers(administrator),
            json={'currentPassword': PASSWORD, 'newPassword': PASSWORD},
        )
        assert_contract_error(reused, 422, 'INVALID_PAYLOAD')
        assert await _failures(isolated_db) == 0


@pytest.mark.parametrize('change', ['password_reset', 'disabled', 'temporary_password_used'])
async def test_login_rejects_a_check_that_became_stale(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    """Recheck the account after a matching password, and count the stale login as a failure."""
    async with client_for_console() as admin, client_for_console() as member, client_for_console() as other:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator)
        user_id, temporary = UUID(issued['userId']), issued['temporaryPassword']

        async def act() -> None:
            now = datetime.now(UTC)
            if change == 'temporary_password_used':
                assert (await log_in(other, USER_EMAIL, temporary)).status_code == 200
                return
            async with isolated_db.begin() as db:
                if change == 'password_reset':
                    # The same password with a new salt is still another issue.
                    _, hashed = prepare_account(USER_EMAIL, temporary)
                    await reset_temporary(db, user_id, hashed=hashed, now=now)
                else:
                    (await db.get_one(Account, user_id)).status = 'disabled'
                    await end_sessions(db, user_id, now=now)

        _run_after_check(monkeypatch, isolated_db, act)
        response = await log_in(member, USER_EMAIL, temporary)

    assert_contract_error(response, 401, 'INVALID_CREDENTIALS')
    assert await _failures(isolated_db) == 1
    async with isolated_db() as db:
        issued_sessions = await db.scalar(
            select(func.count()).select_from(WebSession).where(WebSession.account_id == user_id)
        )
        assert issued_sessions == (1 if change == 'temporary_password_used' else 0)
        rejected = (
            await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
        ).one()
        assert (rejected.event, rejected.outcome, rejected.reason_code, rejected.details) == (
            'login',
            'rejected',
            'INVALID_CREDENTIALS',
            {},
        )


async def test_password_change_rejects_a_check_that_became_stale(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the password an administrator set while the old one was being checked."""
    headers = await issue_session_headers(isolated_db, administrator)
    _, replacement = prepare_account(ADMIN_EMAIL, 'Reset fixture 7!')

    async def reset() -> None:
        async with isolated_db.begin() as db:
            await reset_temporary(db, administrator, hashed=replacement, now=datetime.now(UTC))

    _run_after_check(monkeypatch, isolated_db, reset)
    async with client_for_console() as client:
        response = await client.put(
            f'{API}/me/password',
            headers=headers,
            json={'currentPassword': PASSWORD, 'newPassword': NEW_PASSWORD},
        )
    assert_contract_error(response, 401, 'SESSION_EXPIRED')
    async with isolated_db() as db:
        assert (await db.get_one(Account, administrator)).password_hash == replacement
    assert await _failures(isolated_db) == 0


async def test_unknown_email_and_wrong_password_do_the_same_work(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Run the same statements for an unknown, a disabled and an active account, so timing tells none apart."""
    statements: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_: object) -> None:
        statements.append(statement)

    engine = isolated_db.kw['bind'].sync_engine
    async with client_for_console() as admin, client_for_console() as client:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator)
        async with isolated_db.begin() as db:
            (await db.get_one(Account, UUID(issued['userId']))).status = 'disabled'
        seen = []
        event.listen(engine, 'before_cursor_execute', record)
        try:
            for email, password in (
                ('nobody@example.org', NEW_PASSWORD),
                (USER_EMAIL, issued['temporaryPassword']),
                (ADMIN_EMAIL, NEW_PASSWORD),
            ):
                statements.clear()
                assert_contract_error(await log_in(client, email, password), 401, 'INVALID_CREDENTIALS')
                seen.append(tuple(statements))
        finally:
            event.remove(engine, 'before_cursor_execute', record)
    assert seen[0]
    assert len(set(seen)) == 1
