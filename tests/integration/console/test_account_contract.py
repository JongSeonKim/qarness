import asyncio
import io
import re
import sys

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import event, select, text
from sqlalchemy.exc import OperationalError

from backend.app.console.service import account_sessions, user_management
from backend.app.system.model import Audit
from backend.app.user.model import Account, AccountPermission, LoginFailure, WebSession
from backend.app.user.service import add_human, passwords, prepare_account, sessions
from backend.app.user.service.accounts import AccountIdentity, reset_temporary
from backend.app.user.service.passwords import FailureLimit, replace_password
from backend.app.user.service.sessions import end_sessions, issue_session
from backend.cli import reset_password as cli
from tests.support.cli import cli_environment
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
    create_member,
    log_in,
    session_cookie,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'account_review.yaml').read_text(encoding='utf-8')
)
_NOW = datetime.now(UTC).replace(microsecond=0)
_IP = '127.0.0.1'


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Make the account operation clock advance deterministically."""
    clock = SimpleNamespace(now=_NOW)
    monkeypatch.setattr(account_sessions, 'now_utc', lambda: clock.now)
    monkeypatch.setattr(user_management, 'now_utc', lambda: clock.now)
    return clock


async def _account(
    db: AsyncSession,
    *,
    role: str,
    status: str = 'active',
    password_state: str | None = 'permanent',
    epoch: int = 1,
    existing: UUID | None = None,
) -> Account | None:
    if role == 'missing':
        return None
    if role in ('daemon', 'author'):
        owner = await db.scalar(select(Account.id).where(Account.email_norm == ADMIN_EMAIL))
        agent = Account(id=uuid4(), kind=role, owner_id=owner, status=None if role == 'author' else status)
        db.add(agent)
        await db.flush()
        return agent
    email = f'{uuid4().hex[:8]}@example.org'
    email, hashed = prepare_account(email, PASSWORD)
    account_id = existing or await add_human(db, email=email, hashed_password=hashed, role=role)
    account = await db.get_one(Account, account_id)
    account.status = status
    account.session_epoch = epoch
    if password_state != 'permanent':
        account.must_change_password = True
        account.temporary_password_expires_at = _NOW + (
            timedelta(days=-1) if password_state == 'expired' else timedelta(days=1)
        )
        if password_state == 'consumed':
            account.temporary_password_used_at = _NOW
    await db.flush()
    return account


def _failure_counts(
    db: AsyncSession, *, email: str, email_hits: int, ip_hits: int, email_seconds: int, ip_seconds: int
) -> None:
    qualified = FailureLimit(email, _IP)
    unrelated = FailureLimit('unrelated@example.org', '198.51.100.11')
    db.add_all(
        LoginFailure(
            id=uuid4(),
            email_key=qualified.email_key,
            ip_key=unrelated.ip_key,
            at=_NOW - timedelta(seconds=email_seconds),
        )
        for _ in range(email_hits)
    )
    db.add_all(
        LoginFailure(
            id=uuid4(),
            email_key=unrelated.email_key,
            ip_key=qualified.ip_key,
            at=_NOW - timedelta(seconds=ip_seconds),
        )
        for _ in range(ip_hits)
    )


@pytest.mark.parametrize(
    ('email_hits', 'ip_hits', 'email_seconds', 'ip_seconds', 'status', 'retry'), _CASES['login_limits']
)
async def test_login_limit_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: SimpleNamespace,
    email_hits: int,
    ip_hits: int,
    email_seconds: int,
    ip_seconds: int,
    status: int,
    retry: int | None,
) -> None:
    """Evaluate both rolling limits, including the longer Retry-After and the expiry boundary."""
    async with client_for_console() as owner, client_for_console() as member:
        assert (await log_in(owner, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(owner, administrator)
        async with isolated_db.begin() as db:
            _failure_counts(
                db,
                email=USER_EMAIL,
                email_hits=email_hits,
                ip_hits=ip_hits,
                email_seconds=email_seconds,
                ip_seconds=ip_seconds,
            )
        response = await log_in(member, USER_EMAIL.upper(), issued['temporaryPassword'])
        if retry is None:
            assert response.status_code == status
            assert response.json()['mustChangePassword'] is True
        else:
            assert_contract_error(response, status, 'RATE_LIMITED')
            assert int(response.headers['Retry-After']) == retry
            request_id = UUID(response.headers['x-request-id'])
            async with isolated_db() as db:
                account = await db.get_one(Account, UUID(issued['userId']))
                assert account.temporary_password_used_at is None
                rejected = await db.scalar(select(Audit).where(Audit.request_id == request_id))
                assert rejected is not None
                assert (rejected.event, rejected.source, rejected.outcome, rejected.reason_code) == (
                    'login',
                    'web',
                    'rejected',
                    'RATE_LIMITED',
                )


@pytest.mark.parametrize(('active', 'elapsed', 'matches', 'status', 'remaining', 'code'), _CASES['temporary_login'])
async def test_temporary_login_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: SimpleNamespace,
    *,
    active: bool,
    elapsed: int,
    matches: bool,
    status: int,
    remaining: int,
    code: str | None,
) -> None:
    """Check the actual issue TTL and the limited session expiry on each login vector."""
    async with client_for_console() as owner, client_for_console() as member:
        assert (await log_in(owner, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(owner, administrator)
        assert datetime.fromisoformat(issued['expiresAt']) - _NOW == timedelta(hours=24)
        target_id = UUID(issued['userId'])
        if not active:
            async with isolated_db.begin() as db:
                (await db.get_one(Account, target_id)).status = 'disabled'
        clock.now = _NOW + timedelta(seconds=elapsed)
        response = await log_in(member, USER_EMAIL, issued['temporaryPassword'] if matches else NEW_PASSWORD)
        if code is None:
            assert response.status_code == status
            cookie = SimpleCookie(response.headers['set-cookie'])
            assert int(cookie['__Host-qarness-web-session']['max-age']) == remaining
            async with isolated_db() as db:
                session = (await db.scalars(select(WebSession).where(WebSession.account_id == target_id))).one()
                assert session.scope == 'password_change'
                assert session.expires_at == clock.now + timedelta(seconds=remaining)
        else:
            assert_contract_error(response, status, code)
            async with isolated_db() as db:
                assert (await db.get_one(Account, target_id)).temporary_password_used_at is None


def _fingerprint(account: Account | None) -> tuple | None:
    if account is None:
        return None
    return (
        account.session_epoch,
        account.password_hash,
        account.must_change_password,
        account.temporary_password_expires_at,
        account.temporary_password_used_at,
        account.status,
        account.email_norm,
    )


@pytest.mark.parametrize(
    (
        'actor_role',
        'target_role',
        'self_reset',
        'active',
        'password_state',
        'epoch',
        'requested',
        'status',
        'code',
        'version',
    ),
    _CASES['reissue'],
)
async def test_reissue_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    actor_role: str,
    target_role: str,
    *,
    self_reset: bool,
    active: bool | None,
    password_state: str | None,
    epoch: int | None,
    requested: int,
    status: int,
    code: str | None,
    version: int | None,
) -> None:
    """Exercise S13 actor scope, reissue eligibility, and the current account generation."""
    async with isolated_db.begin() as db:
        target = await _account(
            db,
            role=target_role,
            status='active' if active else 'disabled',
            password_state=password_state,
            epoch=epoch or 1,
            existing=administrator if self_reset else None,
        )
        target_id = target.id if target is not None else uuid4()
        before = _fingerprint(target)
        actor = await db.get_one(Account, administrator)
        if actor_role in ('restricted', 'user'):
            actor = await _account(
                db,
                role='user' if actor_role == 'user' else 'admin',
                password_state='consumed' if actor_role == 'restricted' else 'permanent',
            )
            assert actor is not None
        if actor_role == 'user':
            db.add(AccountPermission(account_id=actor.id, code='console.user.manage', effect='allow'))
        issued = issue_session(db, actor, now=_NOW)
        if actor_role == 'revoked':
            await end_sessions(db, actor.id, now=_NOW)
        actor_id = actor.id

    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/temporary-password',
            headers=actor_headers(actor_id) | session_cookie(issued.token),
            json={'expectedVersion': requested},
        )
    if code is not None:
        assert_contract_error(response, status, code)
        async with isolated_db() as db:
            assert _fingerprint(await db.get(Account, target_id)) == before
            if actor_role == 'admin':
                rejected = (
                    await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
                ).one()
                assert (rejected.event, rejected.source, rejected.outcome, rejected.reason_code) == (
                    'password_reset_admin',
                    's13',
                    'rejected',
                    code,
                )
                assert (rejected.actor_id, rejected.subject_id) == (actor_id, target_id)
    else:
        assert response.status_code == status
        assert response.json()['version'] == version


async def test_user_management_requires_the_effective_permission(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Apply an administrator's individual deny to both the list and reset endpoints."""
    async with isolated_db.begin() as db:
        actor = await db.get_one(Account, administrator)
        token = issue_session(db, actor, now=_NOW).token
        target = await _account(db, role='user')
        assert target is not None
        target_id = target.id
        db.add(AccountPermission(account_id=administrator, code='console.user.manage', effect='deny'))
    async with client_for_console() as client:
        headers = actor_headers(administrator) | session_cookie(token)
        assert_contract_error(await client.get(f'{API}/users', headers=headers), 403, 'FORBIDDEN')
        response = await client.post(
            f'{API}/users/{target_id}/temporary-password', headers=headers, json={'expectedVersion': 1}
        )
        assert_contract_error(response, 403, 'FORBIDDEN')


@pytest.mark.parametrize(
    ('method_path', 'current', 'status', 'code'), [row for row in _CASES['restricted_session'] if '/users' in row[0]]
)
async def test_restricted_users_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    method_path: str,
    *,
    current: bool,
    status: int,
    code: str,
) -> None:
    """Apply restricted-session denial before protected user reads and writes."""
    async with isolated_db.begin() as db:
        actor = await _account(db, role='admin', password_state='consumed')
        assert actor is not None
        token = issue_session(db, actor, now=_NOW).token
        actor_id = actor.id
    method, path = method_path.split(' ')
    async with client_for_console() as client:
        response = await client.request(
            method,
            path.replace('{id}', str(administrator)),
            headers=actor_headers(actor_id) | (session_cookie(token) if current else {}),
            json={'expectedVersion': 1} if method == 'POST' else None,
        )
    assert_contract_error(response, status, code)


@pytest.mark.parametrize(('current', 'proposed', 'status', 'code', 'issues_session'), _CASES['own_password_change'])
async def test_own_password_change_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: SimpleNamespace,
    current: str,
    proposed: str,
    status: int,
    code: str | None,
    *,
    issues_session: bool,
) -> None:
    """Verify current credentials, replay handling, the shared rate limit and quoted response effects."""
    async with isolated_db.begin() as db:
        owner = await db.get_one(Account, administrator)
        token = issue_session(db, owner, now=_NOW).token
        if current == 'admin_reset':
            _, hashed = prepare_account(ADMIN_EMAIL, 'Reset fixture 7!')
            await reset_temporary(db, owner.id, hashed=hashed, now=_NOW)
        if current == 'rate_limited':
            _failure_counts(db, email=ADMIN_EMAIL, email_hits=5, ip_hits=0, email_seconds=0, ip_seconds=0)
        before = _fingerprint(owner)

    async with client_for_console() as client:
        response = await client.put(
            f'{API}/me/password',
            headers=actor_headers(administrator) | session_cookie(token),
            json={
                'currentPassword': NEW_PASSWORD if current == 'wrong' else PASSWORD,
                'newPassword': PASSWORD if proposed == 'reused' else NEW_PASSWORD,
            },
        )
        if code is None:
            assert response.status_code == status
        else:
            assert_contract_error(response, status, code)
        assert (response.cookies.get('__Host-qarness-web-session') is not None) == issues_session

    async with isolated_db() as db:
        owner = await db.get_one(Account, administrator)
        if not issues_session:
            assert _fingerprint(owner) == before
        if current == 'wrong':
            assert len((await db.scalars(select(LoginFailure.id))).all()) == 1
        if issues_session:
            assert before is not None
            assert owner.session_epoch == before[0] + 1


class _ConsoleOutput(io.StringIO):
    def __init__(self, *, terminal: bool, fail: bool) -> None:
        super().__init__()
        self.terminal = terminal
        self.fail = fail
        self.attempts = 0

    def isatty(self) -> bool:
        return self.terminal

    def write(self, text: str) -> int:
        if text.strip():
            self.attempts += 1
            if self.fail:
                raise OSError('synthetic output failure')
        return super().write(text)


def _arrange_reset_fault(
    condition: str, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    if condition == 'db_failure':
        fault = OperationalError(None, None, OSError('synthetic connection loss'))
        monkeypatch.setattr(cli, 'database_state', AsyncMock(side_effect=fault))
    elif condition == 'commit_unknown':

        def lose_commit_reply(_session: Session) -> None:
            raise OperationalError(None, None, OSError('synthetic connection loss at COMMIT'))

        def open_session() -> AsyncSession:
            db = isolated_db()
            event.listen(db.sync_session, 'after_commit', lose_commit_reply, once=True)
            return db

        monkeypatch.setattr(cli, 'async_db_session', open_session)
    elif condition in ('reset_won', 'reissue_won', 'change_won', 'target_changed'):
        reissue = cli._reissue

        async def finish_other_request(identity: AccountIdentity, request_id: UUID) -> cli.ResetResult:
            async with isolated_db.begin() as db:
                other = await db.get_one(Account, identity.id, with_for_update=True)
                if condition == 'target_changed':
                    other.email_norm = 'changed@example.org'
                else:
                    _, hashed = prepare_account(ADMIN_EMAIL, NEW_PASSWORD)
                    await replace_password(db, other.id, hashed=hashed, temporary=condition != 'change_won', now=_NOW)
            return await reissue(identity, request_id)

        monkeypatch.setattr(cli, '_reissue', finish_other_request)


@pytest.mark.parametrize(
    ('target_role', 'active', 'state', 'condition', 'exit_code', 'delta', 'writes'),
    [
        pytest.param(*case, marks=pytest.mark.fresh_db) if case[3] == 'audit_failure' else case
        for case in _CASES['reset_password']
    ],
)
async def test_reset_cli_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    target_role: str,
    *,
    active: bool,
    state: str | None,
    condition: str,
    exit_code: int,
    delta: int | None,
    writes: int,
) -> None:
    """Cover each CLI target, concurrency, transaction and single-delivery contract row."""
    async with isolated_db.begin() as db:
        target = await _account(
            db,
            role='admin' if target_role == 'last_admin' else target_role,
            status='active' if active else 'disabled',
            password_state=state,
            existing=administrator if target_role == 'last_admin' else None,
        )
        target_id = target.id if target else uuid4()
        email = target.email_norm if target and target.email_norm else f'{target_role}@example.org'
        original_epoch = target.session_epoch if target else 0
        if condition == 'audit_failure':
            await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'password_reset_cli')"))

    if condition == 'password_argument':
        proc = await asyncio.create_subprocess_exec(
            str(Path(sys.executable).with_name('qarness')),
            'users',
            'reset-password',
            '--email',
            email,
            '--password',
            PASSWORD,
            env=cli_environment(isolated_db),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        async with asyncio.timeout(10):
            output, stderr = await proc.communicate()
        assert proc.returncode == exit_code
        assert not output and PASSWORD.encode() not in stderr
        async with isolated_db() as db:
            assert (await db.get_one(Account, target_id)).session_epoch == original_epoch
        return

    stdout = _ConsoleOutput(terminal=condition != 'redirected', fail=condition == 'write_failed')
    stderr = io.StringIO()
    monkeypatch.setattr(cli, 'sys', SimpleNamespace(stdout=stdout, stderr=stderr))
    _arrange_reset_fault(condition, isolated_db, monkeypatch)
    if condition == 'invalid_email':
        email = 'invalid-email'

    async with isolated_db.begin() if condition == 'lock_busy' else nullcontext() as blocker:
        if blocker is not None:
            await blocker.execute(select(Account.id).where(Account.id == target_id).with_for_update())
        actual = await cli.reset_password(email)

    assert actual == exit_code
    assert stdout.attempts == writes
    assert re.fullmatch(r'[a-f0-9-]{36} [A-Z_]+\n', stderr.getvalue())
    if exit_code == 0:
        assert re.fullmatch(r'[A-HJ-NP-Za-km-z2-9_-]{16}\n', stdout.getvalue())
    else:
        assert not stdout.getvalue()
    if delta is not None:
        async with isolated_db() as db:
            target = await db.get(Account, target_id)
            winning_delta = int(condition in ('reset_won', 'reissue_won', 'change_won'))
            assert (target.session_epoch if target else 0) == original_epoch + winning_delta + delta


async def test_reset_cli_timeout_reports_only_request_id(
    administrator: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normalize a terminal reset timeout without printing the failing adapter detail."""
    stdout = _ConsoleOutput(terminal=True, fail=False)
    stderr = io.StringIO()
    monkeypatch.setattr(cli, 'sys', SimpleNamespace(stdout=stdout, stderr=stderr))
    monkeypatch.setattr(cli, '_read_target', AsyncMock(side_effect=TimeoutError('synthetic private detail')))
    assert await cli.reset_password(ADMIN_EMAIL) == 1
    assert re.fullmatch(r'[a-f0-9-]{36} UNAVAILABLE\n', stderr.getvalue())
    assert stdout.attempts == 0


@pytest.mark.parametrize(('first', 'second', 'status', 'code'), _CASES['reset_races'])
async def test_reset_race_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    first: str,
    second: str,
    status: int,
    code: str,
) -> None:
    """Send both operations with their original session and expected account version."""
    async with isolated_db.begin() as db:
        root = await db.get_one(Account, administrator)
        root_token = issue_session(db, root, now=_NOW).token
        target = await _account(db, role='admin' if second == 'reverse_reset' else 'user')
        assert target is not None and target.email_norm is not None
        target_headers = actor_headers(target.id) | session_cookie(issue_session(db, target, now=_NOW).token)
        target_id, email = target.id, target.email_norm

    root_headers = actor_headers(administrator) | session_cookie(root_token)
    endpoint = f'{API}/users/{target_id}/temporary-password'

    async with client_for_console() as client:
        if first == 's13':
            response = await client.post(endpoint, headers=root_headers, json={'expectedVersion': 1})
            assert response.status_code == 200
        elif first == 'cli':
            winner = await cli._reissue(AccountIdentity(target_id, email, 1), uuid4())
            assert winner.code == 0
        elif first == 'change':
            response = await client.put(
                f'{API}/me/password',
                headers=target_headers,
                json={'currentPassword': PASSWORD, 'newPassword': NEW_PASSWORD},
            )
            assert response.status_code == 204
        else:
            async with isolated_db.begin() as db:
                disabled = await db.get_one(Account, target_id, with_for_update=True)
                disabled.status = 'disabled'
                await end_sessions(db, disabled.id, now=_NOW)

        if second == 'change':
            response = await client.put(
                f'{API}/me/password',
                headers=target_headers,
                json={'currentPassword': PASSWORD, 'newPassword': NEW_PASSWORD},
            )
        elif second == 'reverse_reset':
            response = await client.post(
                f'{API}/users/{administrator}/temporary-password', headers=target_headers, json={'expectedVersion': 1}
            )
        else:
            response = await client.post(endpoint, headers=root_headers, json={'expectedVersion': 1})
        assert_contract_error(response, status, code)


def _length_password(length: int) -> str:
    return 'a1' + '\U00020000' * (length - 2)


@pytest.mark.parametrize(('length', 'cli_status', 'http', 'code'), _CASES['password_length'])
async def test_first_admin_password_length_vectors(
    isolated_db: async_sessionmaker[AsyncSession],
    length: int,
    cli_status: int,
    http: int,
    code: str | None,
) -> None:
    """Read the Unicode boundary passwords through the real first-admin stdin command."""
    proc = await asyncio.create_subprocess_exec(
        str(Path(sys.executable).with_name('qarness')),
        'users',
        'create',
        '--role',
        'admin',
        '--email',
        ADMIN_EMAIL,
        env=cli_environment(isolated_db),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    password = _length_password(length).encode()
    async with asyncio.timeout(10):
        stdout, stderr = await proc.communicate(password + b'\n')
    assert proc.returncode == cli_status
    assert password not in stdout + stderr
    async with isolated_db() as db:
        assert (await db.scalar(select(Account.id)) is not None) == (cli_status == 0)


@pytest.mark.parametrize('session_scope', ['full', 'restricted'])
@pytest.mark.parametrize(('length', 'cli_status', 'http', 'code'), _CASES['password_length'])
async def test_web_password_length_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    session_scope: str,
    length: int,
    cli_status: int,
    http: int,
    code: str | None,
) -> None:
    """Count Unicode code points in both full and limited session HTTP password changes."""
    restricted = session_scope == 'restricted'
    async with isolated_db.begin() as db:
        actor = await _account(db, role='user', password_state='consumed' if restricted else 'permanent')
        assert actor is not None
        actor_id = actor.id
        token = issue_session(db, actor, now=_NOW).token
    body = {'newPassword': _length_password(length)}
    if not restricted:
        body['currentPassword'] = PASSWORD
    async with client_for_console() as client:
        response = await client.put(
            f'{API}/me/password', headers=actor_headers(actor_id) | session_cookie(token), json=body
        )
        if code is not None:
            assert_contract_error(response, http, code)
        else:
            assert response.status_code == http


_INPUT_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'password_change_inputs.yaml').read_text(encoding='utf-8')
)['password_change_inputs']


@pytest.mark.parametrize(('scope', 'body', 'status', 'code'), _INPUT_CASES)
async def test_password_change_input_by_session_scope(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    scope: str,
    body: dict[str, str],
    status: int,
    code: str | None,
) -> None:
    """Apply each scope's password format and reject replay with a revoked restricted session."""
    async with isolated_db.begin() as db:
        actor = await _account(
            db, role='user', password_state='consumed' if scope == 'password_change' else 'permanent'
        )
        assert actor is not None
        _, actor.password_hash = prepare_account(ADMIN_EMAIL, 'Example2!')
        headers = actor_headers(actor.id) | session_cookie(issue_session(db, actor, now=_NOW).token)
    async with client_for_console() as client:
        result = await client.put(f'{API}/me/password', headers=headers, json=body)
        if code is not None:
            assert_contract_error(result, status, code)
        else:
            assert result.status_code == status
            if scope == 'password_change':
                replay = await client.put(f'{API}/me/password', headers=headers, json=body)
                assert_contract_error(replay, 401, 'SESSION_EXPIRED')


async def test_password_change_requires_an_admin_to_have_been_created(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Gate the password change route while the instance is still empty."""
    async with client_for_console() as client:
        result = await client.put(f'{API}/me/password', json={'newPassword': NEW_PASSWORD})
        assert_contract_error(result, 409, 'ADMIN_REQUIRED')


@pytest.mark.parametrize(
    ('method', 'path', 'body'),
    [
        ('POST', '/users', {}),
        ('POST', '/users/not-a-uuid/temporary-password', {'expectedVersion': 1}),
        ('PUT', '/me/password', {}),
        ('GET', '/projects/00000000-0000-4000-8000-000000000001/tools/not-a-uuid', None),
        ('PUT', '/projects/00000000-0000-4000-8000-000000000001/tools/not-a-uuid', {}),
    ],
)
async def test_console_validation_precedes_session_authentication(
    administrator: UUID, method: str, path: str, body: dict | None
) -> None:
    """Validate the route's body or UUID parameters before rejecting an absent session."""
    async with client_for_console() as client:
        response = await client.request(method, API + path, headers=ORIGIN_HEADER, json=body)
    assert_contract_error(response, 422, 'INVALID_PAYLOAD')


@pytest.mark.parametrize('expires_during_hash', [False, True], ids=['before-auth', 'before-write'])
async def test_restricted_password_change_rejects_exact_expiry(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    *,
    expires_during_hash: bool,
) -> None:
    """Reject at the exact temporary-password deadline before authentication or after hashing."""
    async with isolated_db.begin() as db:
        target = await _account(db, role='user', password_state='consumed')
        assert target is not None
        target.temporary_password_expires_at = _NOW
        actor_id = target.id
        token = issue_session(db, target, now=_NOW - timedelta(minutes=1)).token
        before = _fingerprint(target)

    now = _NOW - timedelta(seconds=1) if expires_during_hash else _NOW
    monkeypatch.setattr(sessions, 'now_utc', lambda: now)
    original_hash = passwords.hash_password

    async def hash_at_expiry(value: str) -> str:
        nonlocal now
        now = _NOW
        return await original_hash(value)

    monkeypatch.setattr(passwords, 'hash_password', hash_at_expiry)
    async with client_for_console() as client:
        response = await client.put(
            f'{API}/me/password',
            headers=actor_headers(actor_id) | session_cookie(token),
            json={'newPassword': NEW_PASSWORD},
        )
    assert_contract_error(response, 401, 'TEMPORARY_PASSWORD_EXPIRED')
    async with isolated_db() as db:
        assert _fingerprint(await db.get(Account, actor_id)) == before


@pytest.mark.parametrize(
    ('removed', 'status', 'code'), [('session', 401, 'SESSION_EXPIRED'), ('permission', 403, 'FORBIDDEN')]
)
async def test_reissue_rechecks_authorized_actor_before_writing(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    removed: str,
    status: int,
    code: str,
) -> None:
    """Reject an authenticated write if its exact session or permission disappears before locking."""
    async with isolated_db.begin() as db:
        actor = await db.get_one(Account, administrator)
        token = issue_session(db, actor, now=_NOW).token
        await db.flush()
        session_id = await db.scalar(select(WebSession.id).where(WebSession.account_id == administrator))
        assert session_id is not None
        issue_session(db, actor, now=_NOW)
        target = await _account(db, role='user')
        assert target is not None
        target_id = target.id
        before = _fingerprint(target)

    original_new_temporary = passwords.new_temporary

    async def prepare_after_revocation() -> tuple[str, str]:
        async with isolated_db.begin() as db:
            if removed == 'session':
                await sessions.revoke_session(db, session_id, now=_NOW)
            else:
                db.add(AccountPermission(account_id=administrator, code='console.user.manage', effect='deny'))
        return await original_new_temporary()

    monkeypatch.setattr(passwords, 'new_temporary', prepare_after_revocation)
    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/temporary-password',
            headers=actor_headers(administrator) | session_cookie(token),
            json={'expectedVersion': 1},
        )
    assert_contract_error(response, status, code)
    async with isolated_db() as db:
        assert _fingerprint(await db.get(Account, target_id)) == before
