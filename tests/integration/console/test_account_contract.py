import asyncio
import io
import re
import sys

from collections import Counter
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http.cookies import SimpleCookie
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import event, select, text, update
from sqlalchemy.exc import OperationalError

from backend.app.catalog.service import projects
from backend.app.console.service import account_sessions, user_management
from backend.app.execution.model.rounds import Round, RoundAssignee
from backend.app.execution.service import rounds
from backend.app.system.model import Audit
from backend.app.user.model import (
    Account,
    AccountPermission,
    AccountProject,
    AccountRole,
    AgentProfile,
    AuthorKey,
    DaemonOwner,
    DaemonRegistration,
    LoginFailure,
    WebSession,
)
from backend.app.user.service import add_human, passwords, prepare_account, sessions
from backend.app.user.service.accounts import AccountIdentity, reset_temporary
from backend.app.user.service.passwords import FailureLimit, replace_password
from backend.app.user.service.sessions import end_sessions, issue_session
from backend.cli import reset_password as cli
from backend.common.http import COOKIE_NAME
from backend.common.response.contract_error import ContractError
from backend.core import registrar
from tests.support.cli import cli_environment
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
_IP = '127.0.0.1'


@pytest.fixture
def now() -> datetime:
    """The time this test runs, so that what it issues is still live however long the suite has run."""
    return datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch, now: datetime) -> SimpleNamespace:
    """Make the account operation clock advance deterministically."""
    clock = SimpleNamespace(now=now)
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
    now: datetime,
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
        account.temporary_password_expires_at = now + (
            timedelta(days=-1) if password_state == 'expired' else timedelta(days=1)
        )
        if password_state == 'consumed':
            account.temporary_password_used_at = now
    await db.flush()
    return account


def _failure_counts(
    db: AsyncSession, *, email: str, email_hits: int, ip_hits: int, email_seconds: int, ip_seconds: int, now: datetime
) -> None:
    qualified = FailureLimit(email, _IP)
    unrelated = FailureLimit('unrelated@example.org', '198.51.100.11')
    db.add_all(
        LoginFailure(
            id=uuid4(),
            email_key=qualified.email_key,
            ip_key=unrelated.ip_key,
            at=now - timedelta(seconds=email_seconds),
        )
        for _ in range(email_hits)
    )
    db.add_all(
        LoginFailure(
            id=uuid4(),
            email_key=unrelated.email_key,
            ip_key=qualified.ip_key,
            at=now - timedelta(seconds=ip_seconds),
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
    now: datetime,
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
                now=now,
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


@pytest.mark.parametrize(
    ('header', 'blocked_ip', 'other_status'),
    [('Fly-Client-IP', '203.0.113.7', 200), ('', _IP, 429)],
    ids=['trusted-header', 'ignored-header'],
)
async def test_login_ip_limit_follows_the_configured_header(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    header: str,
    blocked_ip: str,
    other_status: int,
) -> None:
    """Block only the failing visitor behind a trusted proxy, and ignore a forged header without one."""
    monkeypatch.setattr(registrar.settings, 'CLIENT_IP_HEADER', header)
    async with isolated_db.begin() as db:
        exhausted = FailureLimit('unrelated@example.org', blocked_ip)
        db.add_all(
            LoginFailure(id=uuid4(), email_key=exhausted.email_key, ip_key=exhausted.ip_key, at=clock.now)
            for _ in range(30)
        )
    async with client_for_console() as client:
        for visitor, status in (('203.0.113.7', 429), ('203.0.113.8', other_status)):
            client.headers['Fly-Client-IP'] = visitor
            assert (await log_in(client, ADMIN_EMAIL, PASSWORD)).status_code == status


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
    now: datetime,
) -> None:
    """Check the actual issue TTL and the limited session expiry on each login vector."""
    async with client_for_console() as owner, client_for_console() as member:
        assert (await log_in(owner, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(owner, administrator)
        assert datetime.fromisoformat(issued['expiresAt']) - now == timedelta(hours=24)
        target_id = UUID(issued['userId'])
        if not active:
            async with isolated_db.begin() as db:
                (await db.get_one(Account, target_id)).status = 'disabled'
        clock.now = now + timedelta(seconds=elapsed)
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


async def _seed_personal_key(db: AsyncSession, owner_id: UUID, *, now: datetime) -> None:
    personal_id = uuid4()
    db.add(Account(id=personal_id, kind='author', owner_id=owner_id))
    await db.flush()
    db.add(AccountRole(account_id=personal_id, role='agent'))
    key_id = uuid4()
    db.add(
        AuthorKey(
            id=key_id,
            account_id=personal_id,
            digest=sha256(str(key_id).encode()).digest(),
            issued_at=now,
        )
    )
    await db.flush()


async def _author_state(db: AsyncSession, owner_id: UUID) -> tuple[UUID | None, list[tuple]]:
    personal_id = await db.scalar(select(Account.id).where(Account.owner_id == owner_id, Account.kind == 'author'))
    rows = await db.execute(
        select(AuthorKey.id, AuthorKey.account_id, AuthorKey.digest, AuthorKey.issued_at, AuthorKey.revoked_at)
        .where(AuthorKey.account_id == personal_id)
        .order_by(AuthorKey.id)
    )
    return personal_id, [tuple(row) for row in rows]


async def _session_state(db: AsyncSession, account_id: UUID) -> list[tuple]:
    rows = await db.execute(
        select(WebSession.id, WebSession.revoked_at, WebSession.epoch, WebSession.scope, WebSession.expires_at)
        .where(WebSession.account_id == account_id)
        .order_by(WebSession.id)
    )
    return [tuple(row) for row in rows]


async def _access_state(db: AsyncSession, account_id: UUID) -> tuple[list[str], list[UUID], list[tuple]]:
    roles = list(
        await db.scalars(
            select(AccountRole.role).where(AccountRole.account_id == account_id).order_by(AccountRole.role)
        )
    )
    projects = list(
        await db.scalars(
            select(AccountProject.project_id)
            .where(AccountProject.account_id == account_id)
            .order_by(AccountProject.project_id)
        )
    )
    profiles = [
        tuple(row)
        for row in await db.execute(
            select(
                AgentProfile.id,
                AgentProfile.kind,
                AgentProfile.name,
                AgentProfile.revision,
                AgentProfile.model,
            )
            .where(AgentProfile.owner_id == account_id)
            .order_by(AgentProfile.kind, AgentProfile.id)
        )
    ]
    return roles, projects, profiles


async def _arrange_account_fault(db: AsyncSession, condition: str | None, audit_event: str) -> None:
    if condition == 'author_keys':
        await db.execute(text('ALTER TABLE author_key ADD CONSTRAINT reject_reactivate_key CHECK (revoked_at IS NULL)'))
    elif condition == 'device_registration':
        await db.execute(
            text('ALTER TABLE daemon_registration ADD CONSTRAINT reject_retirement CHECK (retired_at IS NULL)')
        )
    elif condition == 'success_audit':
        await db.execute(text(f"ALTER TABLE audit ADD CONSTRAINT reject_success CHECK (event <> '{audit_event}')"))
    elif condition == 'commit':
        await db.execute(
            text(
                f"""
                CREATE FUNCTION reject_success_commit() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.event = '{audit_event}' THEN
                        RAISE EXCEPTION 'synthetic commit failure';
                    END IF;
                    RETURN NEW;
                END;
                $$
                """
            )
        )
        await db.execute(
            text(
                """
                CREATE CONSTRAINT TRIGGER reject_success_commit
                AFTER INSERT ON audit
                DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW EXECUTE FUNCTION reject_success_commit()
                """
            )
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
    now: datetime,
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
            now=now,
        )
        target_id = target.id if target is not None else uuid4()
        before = _fingerprint(target)
        actor = await db.get_one(Account, administrator)
        if actor_role in ('restricted', 'user'):
            actor = await _account(
                db,
                role='user' if actor_role == 'user' else 'admin',
                password_state='consumed' if actor_role == 'restricted' else 'permanent',
                now=now,
            )
            assert actor is not None
        if actor_role == 'user':
            db.add(AccountPermission(account_id=actor.id, code='console.user.manage', effect='allow'))
        issued = issue_session(db, actor, now=now)
        if actor_role == 'revoked':
            await end_sessions(db, actor.id, now=now)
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
                assert rejected.details == {'actorRole': 'admin'}
    else:
        assert response.status_code == status
        assert response.json()['version'] == version
        async with isolated_db() as db:
            recorded = await db.scalar(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
            assert recorded is not None
            assert (recorded.event, recorded.source, recorded.outcome, recorded.details) == (
                'password_reset_admin',
                's13',
                'success',
                {'actorRole': 'admin'},
            )


@pytest.mark.parametrize(
    (
        'actor_role',
        'target_role',
        'self_reactivate',
        'target_status',
        'epoch',
        'requested',
        'failure_point',
        'status',
        'code',
        'version',
    ),
    [
        pytest.param(*case, marks=pytest.mark.fresh_db)
        if case[6] in ('author_keys', 'success_audit', 'commit')
        else case
        for case in _CASES['reactivate']
    ],
)
async def test_reactivate_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: SimpleNamespace,
    actor_role: str,
    target_role: str,
    *,
    self_reactivate: bool,
    target_status: str,
    epoch: int,
    requested: int,
    failure_point: str | None,
    status: int,
    code: str | None,
    version: int,
    now: datetime,
) -> None:
    """Exercise reactivation authority, version conflicts, rollback faults and the new generation."""
    consumed_start = (
        actor_role == 'admin'
        and target_role == 'user'
        and not self_reactivate
        and target_status == 'disabled'
        and failure_point is None
        and status == 200
    )
    async with isolated_db.begin() as db:
        target = await _account(
            db,
            role=target_role,
            status=target_status,
            password_state='consumed' if consumed_start else 'permanent',
            epoch=epoch,
            existing=administrator if self_reactivate else None,
            now=now,
        )
        target_id = target.id if target is not None else uuid4()
        if target_role in ('admin', 'user'):
            assert target is not None
            await _seed_personal_key(db, target.id, now=now)
            issue_session(db, target, now=now)
        before = _fingerprint(target)
        before_authors = await _author_state(db, target_id)
        actor = await db.get_one(Account, administrator)
        if actor_role in ('restricted', 'user'):
            actor = await _account(
                db,
                role='user' if actor_role == 'user' else 'admin',
                password_state='consumed' if actor_role == 'restricted' else 'permanent',
                now=now,
            )
            assert actor is not None
        if actor_role == 'user':
            db.add(AccountPermission(account_id=actor.id, code='console.user.manage', effect='allow'))
        issued = issue_session(db, actor, now=now)
        if actor_role == 'revoked':
            await end_sessions(db, actor.id, now=now)
        actor_id = actor.id
        await db.flush()
        before_sessions = await _session_state(db, target_id)
        await _arrange_account_fault(db, failure_point, 'account_enabled')

    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/reactivate',
            headers=actor_headers(actor_id) | session_cookie(issued.token),
            json={'expectedVersion': requested},
        )
    if code is not None:
        assert_contract_error(response, status, code)
        assert 'temporaryPassword' not in response.text
        if before is not None and before[1] is not None:
            assert before[1] not in response.text
        async with isolated_db() as db:
            assert _fingerprint(await db.get(Account, target_id)) == before
            assert await _author_state(db, target_id) == before_authors
            assert await _session_state(db, target_id) == before_sessions
            assert not (
                await db.scalars(select(Audit).where(Audit.event == 'account_enabled', Audit.outcome == 'success'))
            ).all()
            if status >= 500:
                assert not (await db.scalars(select(Audit).where(Audit.event == 'account_enabled'))).all()
            if actor_role == 'admin' and requested >= 1 and status < 500:
                rejected = (
                    await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
                ).one()
                assert (rejected.event, rejected.source, rejected.outcome, rejected.reason_code) == (
                    'account_enabled',
                    's13',
                    'rejected',
                    code,
                )
                assert (rejected.actor_id, rejected.subject_id) == (actor_id, target_id)
                assert rejected.details == {'actorRole': 'admin'}
    else:
        assert response.status_code == status
        assert response.headers['cache-control'] == 'no-store'
        payload = response.json()
        assert payload['userId'] == str(target_id)
        assert payload['version'] == version
        assert re.fullmatch(r'[A-HJ-NP-Za-km-z2-9_-]{16}', payload['temporaryPassword'])
        assert datetime.fromisoformat(payload['expiresAt']) == clock.now + timedelta(hours=24)
        async with isolated_db() as db:
            current = await db.get(Account, target_id)
            assert current is not None and before is not None
            assert (current.status, current.session_epoch, current.must_change_password) == ('active', version, True)
            if consumed_start:
                assert before[4] == now
            assert current.temporary_password_used_at is None
            assert current.temporary_password_expires_at == clock.now + timedelta(hours=24)
            assert current.password_hash is not None
            assert current.password_hash != before[1]
            assert current.password_hash not in response.text
            personal_id, after_authors = await _author_state(db, target_id)
            assert personal_id == before_authors[0]
            before_keys = before_authors[1]
            assert len(after_authors) == len(before_keys) == 1
            assert after_authors[0][:4] == before_keys[0][:4]
            assert after_authors[0][4] is not None
            recorded = (
                await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
            ).one()
            assert (
                recorded.event,
                recorded.source,
                recorded.actor_id,
                recorded.subject_id,
                recorded.outcome,
                recorded.reason_code,
            ) == ('account_enabled', 's13', actor_id, target_id, 'success', None)
            assert recorded.details == {'actorRole': 'admin'}
            assert payload['temporaryPassword'] not in str(recorded.details)


async def test_reactivate_flow_restores_access_and_invalidates_old_credentials(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: SimpleNamespace,
) -> None:
    """Disable a member with a session and author key, then reactivate and recover through the new password."""
    async with client_for_console() as admin, client_for_console() as member, client_for_console() as fresh:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        project = await admin.post(
            f'{API}/projects', headers=actor_headers(administrator), json={'name': '품질', 'key': 'QA'}
        )
        assert project.status_code == 201
        project_id = UUID(project.json()['id'])
        issued = await create_member(admin, administrator, project_ids=[str(project_id)])
        user_id = UUID(issued['userId'])
        assert (await log_in(member, USER_EMAIL, issued['temporaryPassword'])).status_code == 200
        changed = await member.put(
            f'{API}/me/password', headers=actor_headers(user_id), json={'newPassword': NEW_PASSWORD}
        )
        assert changed.status_code == 204
        old_session = member.cookies[COOKIE_NAME]
        key = await member.post(f'{API}/me/author-key', headers=actor_headers(user_id))
        assert key.status_code == 201
        old_key = key.json()['secret']
        async with isolated_db.begin() as db:
            target = await db.get_one(Account, user_id)
            access = await _access_state(db, user_id)
            old_session_id = await db.scalar(
                select(WebSession.id).where(WebSession.account_id == user_id, WebSession.revoked_at.is_(None))
            )
            assert old_session_id is not None
            version = target.session_epoch

        disable = f'{API}/users/{user_id}/disable'
        disabled = await admin.post(disable, headers=actor_headers(administrator), json={'expectedVersion': version})
        assert disabled.status_code == 204, disabled.text
        assert disabled.content == b''
        assert disabled.headers['cache-control'] == 'no-store'
        expected_version = version + 1
        listed = (await admin.get(f'{API}/users')).json()
        assert [(row['status'], row['version']) for row in listed if row['userId'] == str(user_id)] == [
            ('disabled', expected_version)
        ]
        assert_contract_error(await member.get(f'{API}/me'), 401, 'SESSION_EXPIRED')
        assert_contract_error(
            await fresh.post('/api/v1/author/tools/guide_get', headers={'Authorization': f'Bearer {old_key}'}, json={}),
            401,
            'INVALID_CREDENTIALS',
        )
        assert_contract_error(await log_in(fresh, USER_EMAIL, NEW_PASSWORD), 401, 'INVALID_CREDENTIALS')
        # A lost response is retried with the version the list showed before.
        assert_contract_error(
            await admin.post(disable, headers=actor_headers(administrator), json={'expectedVersion': version}),
            409,
            'STALE_REVISION',
        )
        async with isolated_db() as db:
            assert (await db.get_one(Account, user_id)).session_epoch == expected_version
            successes = select(Audit).where(Audit.event == 'account_disabled', Audit.outcome == 'success')
            assert len((await db.scalars(successes)).all()) == 1

        response = await admin.post(
            f'{API}/users/{user_id}/reactivate',
            headers=actor_headers(administrator),
            json={'expectedVersion': expected_version},
        )
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        payload = response.json()
        assert payload['version'] == expected_version + 1
        assert datetime.fromisoformat(payload['expiresAt']) == clock.now + timedelta(hours=24)
        new_temporary = payload['temporaryPassword']

        assert_contract_error(await fresh.get(f'{API}/me', headers=session_cookie(old_session)), 401, 'SESSION_EXPIRED')
        assert_contract_error(
            await fresh.post(
                '/api/v1/author/tools/guide_get',
                headers={'Authorization': f'Bearer {old_key}'},
                json={},
            ),
            401,
            'INVALID_CREDENTIALS',
        )
        assert_contract_error(await log_in(fresh, USER_EMAIL, NEW_PASSWORD), 401, 'INVALID_CREDENTIALS')
        new_login = await log_in(fresh, USER_EMAIL, new_temporary)
        assert new_login.status_code == 200
        assert new_login.json() == {'userId': str(user_id), 'mustChangePassword': True}
        assert_contract_error(await fresh.get(f'{API}/me'), 403, 'PASSWORD_CHANGE_REQUIRED')
        new_change = await fresh.put(
            f'{API}/me/password', headers=actor_headers(user_id), json={'newPassword': NEW_PASSWORD}
        )
        assert new_change.status_code == 204
        me = await fresh.get(f'{API}/me')
        assert me.status_code == 200
        body = me.json()
        assert body['role'] == 'user'
        assert body['accessibleProjects'] == [{'id': str(project_id), 'key': 'QA', 'name': '품질'}]
    async with isolated_db() as db:
        assert (await db.get_one(Account, user_id)).status == 'active'
        assert await _access_state(db, user_id) == access
        personal_id = await db.scalar(select(Account.id).where(Account.owner_id == user_id, Account.kind == 'author'))
        assert personal_id is not None
        keys = list(await db.scalars(select(AuthorKey).where(AuthorKey.account_id == personal_id)))
        assert len(keys) == 1 and keys[0].revoked_at is not None
        assert (await db.get_one(WebSession, old_session_id)).revoked_at is not None


async def test_reactivate_race_vector(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], now: datetime
) -> None:
    """Run two concurrent reactivations and keep only one winner and its newly issued credentials."""
    race = _CASES['reactivate_race']
    async with client_for_console() as admin, client_for_console() as target_client:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator)
        target_id = UUID(issued['userId'])
        old_temporary = issued['temporaryPassword']
        assert (await log_in(target_client, USER_EMAIL, old_temporary)).status_code == 200
        changed = await target_client.put(
            f'{API}/me/password', headers=actor_headers(target_id), json={'newPassword': NEW_PASSWORD}
        )
        assert changed.status_code == 204
        key = await target_client.post(f'{API}/me/author-key', headers=actor_headers(target_id))
        assert key.status_code == 201
        old_key = key.json()['secret']
        async with isolated_db.begin() as db:
            target = await db.get_one(Account, target_id)
            target.status = 'disabled'
            target.session_epoch = race['expectedVersion']
            await db.flush()
            old_session = issue_session(db, target, now=now).token
            admin_b = await _account(db, role='admin', now=now)
            assert admin_b is not None
            admin_a_token = issue_session(db, await db.get_one(Account, administrator), now=now).token
            admin_b_token = issue_session(db, admin_b, now=now).token
            admin_b_id = admin_b.id
    actor_a_headers = actor_headers(administrator) | session_cookie(admin_a_token)
    actor_b_headers = actor_headers(admin_b_id) | session_cookie(admin_b_token)
    async with client_for_console() as fresh:
        responses = await asyncio.gather(
            fresh.post(
                f'{API}/users/{target_id}/reactivate',
                headers=actor_a_headers,
                json={'expectedVersion': race['expectedVersion']},
            ),
            fresh.post(
                f'{API}/users/{target_id}/reactivate',
                headers=actor_b_headers,
                json={'expectedVersion': race['expectedVersion']},
            ),
        )
        actual: list[tuple[int, str | None]] = []
        reveals = 0
        winner_temporary = None
        for response in responses:
            if response.status_code == 200:
                reveals += 1
                winner_temporary = response.json()['temporaryPassword']
                actual.append((response.status_code, None))
            else:
                code = ContractError.model_validate(response.json()).code
                assert_contract_error(response, response.status_code, code)
                actual.append((response.status_code, code))
        assert Counter(actual) == Counter(tuple(row) for row in race['results'])
        assert reveals == race['reveals']
        assert winner_temporary is not None

        old_session_status, old_session_code = race['old_session']
        assert_contract_error(
            await fresh.get(f'{API}/me', headers=session_cookie(old_session)), old_session_status, old_session_code
        )
        old_key_status, old_key_code = race['old_key']
        assert_contract_error(
            await fresh.post('/api/v1/author/tools/guide_get', headers={'Authorization': f'Bearer {old_key}'}, json={}),
            old_key_status,
            old_key_code,
        )
        old_password_status, old_password_code = race['old_password']
        assert_contract_error(await log_in(fresh, USER_EMAIL, NEW_PASSWORD), old_password_status, old_password_code)
        old_temp_status, old_temp_code = race['old_temporary_password']
        assert_contract_error(await log_in(fresh, USER_EMAIL, old_temporary), old_temp_status, old_temp_code)
        first = race['first_login']
        first_login = await log_in(fresh, USER_EMAIL, winner_temporary)
        assert first_login.status_code == first['status']
        assert first_login.json() == {'userId': str(target_id), 'mustChangePassword': first['mustChangePassword']}
        cookie = SimpleCookie(first_login.headers['set-cookie'])['__Host-qarness-web-session']
        assert int(cookie['max-age']) <= first['max_seconds']
    async with isolated_db() as db:
        success_events = list(
            await db.scalars(select(Audit.event).where(Audit.event == 'account_enabled', Audit.outcome == 'success'))
        )
        assert success_events == race['success_events']


async def test_reactivate_does_not_create_a_personal_author_account(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], now: datetime
) -> None:
    """Reactivate a human without a personal author identity without provisioning one."""
    async with isolated_db.begin() as db:
        target = await _account(db, role='user', status='disabled', epoch=4, now=now)
        assert target is not None
        target_id = target.id
        token = issue_session(db, await db.get_one(Account, administrator), now=now).token
    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/reactivate',
            headers=actor_headers(administrator) | session_cookie(token),
            json={'expectedVersion': 4},
        )
    assert response.status_code == 200
    assert response.json()['version'] == 5
    async with isolated_db() as db:
        assert (
            await db.scalar(select(Account.id).where(Account.owner_id == target_id, Account.kind == 'author'))
        ) is None
        assert not (await db.scalars(select(AuthorKey))).all()


async def test_temporary_use_reactivation_vector(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Disable and reactivate an account, then reject login with the earlier temporary password."""
    actions, results, restricted_sessions = next(row for row in _CASES['temporary_use'] if 'reactivate' in row[0])
    assert actions == ['disable', 'reactivate', 'login']
    async with client_for_console() as admin, client_for_console() as member:
        assert (await log_in(admin, ADMIN_EMAIL, PASSWORD)).status_code == 200
        issued = await create_member(admin, administrator)
        user_id = UUID(issued['userId'])
        async with isolated_db.begin() as db:
            target = await db.get_one(Account, user_id)
            target.status = 'disabled'
            expected_version = target.session_epoch
        response = await admin.post(
            f'{API}/users/{user_id}/reactivate',
            headers=actor_headers(administrator),
            json={'expectedVersion': expected_version},
        )
        assert response.status_code == 200
        login = await log_in(member, USER_EMAIL, issued['temporaryPassword'])
        assert_contract_error(login, results[0], 'INVALID_CREDENTIALS')
    async with isolated_db() as db:
        sessions = list(await db.scalars(select(WebSession).where(WebSession.account_id == user_id)))
        assert len(sessions) == restricted_sessions


async def test_user_management_requires_the_effective_permission(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], now: datetime
) -> None:
    """Apply an administrator's individual deny to the list and account write endpoints."""
    async with isolated_db.begin() as db:
        actor = await db.get_one(Account, administrator)
        token = issue_session(db, actor, now=now).token
        target = await _account(db, role='user', now=now)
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
        response = await client.post(
            f'{API}/users/{target_id}/reactivate', headers=headers, json={'expectedVersion': 1}
        )
        assert_contract_error(response, 403, 'FORBIDDEN')
        response = await client.post(f'{API}/users/{target_id}/disable', headers=headers, json={'expectedVersion': 1})
        assert_contract_error(response, 403, 'FORBIDDEN')


@pytest.mark.parametrize('suffix', ['temporary-password', 'disable', 'reactivate'])
@pytest.mark.parametrize('origin', [None, 'https://other.example.org'], ids=['missing', 'mismatched'])
async def test_user_management_writes_require_origin(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], suffix: str, origin: str | None, now: datetime
) -> None:
    """Apply the Origin check to the administrator's account writes."""
    async with isolated_db.begin() as db:
        target = await _account(
            db, role='user', status='disabled' if suffix == 'reactivate' else 'active', epoch=4, now=now
        )
        assert target is not None
        target_id = target.id
        token = issue_session(db, await db.get_one(Account, administrator), now=now).token
    headers = actor_headers(administrator) | session_cookie(token)
    if origin is None:
        headers.pop('Origin')
    else:
        headers['Origin'] = origin
    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/{suffix}',
            headers=headers,
            json={'expectedVersion': 4},
        )
    assert_contract_error(response, 403, 'ORIGIN_MISMATCH')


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
    now: datetime,
) -> None:
    """Apply restricted-session denial before protected user reads and writes."""
    async with isolated_db.begin() as db:
        actor = await _account(db, role='admin', password_state='consumed', now=now)
        assert actor is not None
        token = issue_session(db, actor, now=now).token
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
    now: datetime,
) -> None:
    """Verify current credentials, replay handling, the shared rate limit and quoted response effects."""
    async with isolated_db.begin() as db:
        owner = await db.get_one(Account, administrator)
        token = issue_session(db, owner, now=now).token
        if current == 'admin_reset':
            _, hashed = prepare_account(ADMIN_EMAIL, 'Reset fixture 7!')
            await reset_temporary(db, owner.id, hashed=hashed, now=now)
        if current == 'rate_limited':
            _failure_counts(db, email=ADMIN_EMAIL, email_hits=5, ip_hits=0, email_seconds=0, ip_seconds=0, now=now)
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
        password_audit = await db.scalar(
            select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id']))
        )
        if current == 'admin_reset':
            assert password_audit is None
        else:
            assert password_audit is not None
            assert (password_audit.event, password_audit.outcome, password_audit.details) == (
                'password_changed',
                'success' if code is None else 'rejected',
                {'actorRole': 'admin'},
            )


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
    condition: str, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch, *, now: datetime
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
                    await replace_password(db, other.id, hashed=hashed, temporary=condition != 'change_won', now=now)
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
    now: datetime,
) -> None:
    """Cover each CLI target, concurrency, transaction and single-delivery contract row."""
    async with isolated_db.begin() as db:
        target = await _account(
            db,
            role='admin' if target_role == 'last_admin' else target_role,
            status='active' if active else 'disabled',
            password_state=state,
            existing=administrator if target_role == 'last_admin' else None,
            now=now,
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
    _arrange_reset_fault(condition, isolated_db, monkeypatch, now=now)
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
    now: datetime,
) -> None:
    """Send both operations with their original session and expected account version."""
    async with isolated_db.begin() as db:
        root = await db.get_one(Account, administrator)
        root_token = issue_session(db, root, now=now).token
        target = await _account(db, role='admin' if second == 'reverse_reset' else 'user', now=now)
        assert target is not None and target.email_norm is not None
        target_headers = actor_headers(target.id) | session_cookie(issue_session(db, target, now=now).token)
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
                await end_sessions(db, disabled.id, now=now)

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


async def _seed_registration(db: AsyncSession, owner_id: UUID, *, now: datetime) -> None:
    (await db.get_one(DaemonOwner, owner_id)).last_epoch = 1
    db.add(
        DaemonRegistration(
            owner_id=owner_id,
            epoch=1,
            device_id='D2',
            device_name='Desk',
            os='macos',
            arch='arm64',
            approved_at=now,
            credential_hash=sha256(owner_id.bytes).digest(),
            credential_expires_at=now + timedelta(days=30),
        )
    )


async def _seed_rounds(
    db: AsyncSession, state: str, *, administrator: UUID, target_id: UUID, now: datetime
) -> list[UUID]:
    """Put the target on an open round, with or without someone who can take its place."""
    project = await projects.create_project(db, key='QA', name='QA')
    # With no other assignee, the creator and then a project manager stand in.
    creator = administrator
    if state == 'no_candidate':
        creator = target_id
        db.add(AccountPermission(account_id=administrator, code='console.project.manage', effect='deny'))
    created: list[UUID] = []
    for _ in ('open', 'finalized'):
        round_id, _number = await rounds.create(
            db,
            project.id,
            actor=creator,
            name=None,
            urls={'web': 'https://example.org'},
            version='v1',
            refs={},
            users=[target_id],
            cases=[],
            now=now,
        )
        created.append(round_id)
    await db.execute(update(Round).where(Round.id == created[1]).values(status='finalized'))
    return created


async def _wait_for_lock_waiters(sessions: async_sessionmaker[AsyncSession], count: int) -> None:
    query = text(
        "select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
    )
    while True:
        async with sessions() as db:
            if await db.scalar(query) >= count:
                return
        await asyncio.sleep(0.01)


async def _deactivation_state(db: AsyncSession, target_id: UUID) -> tuple:
    """Read everything a deactivation could change."""
    return (
        _fingerprint(await db.get(Account, target_id)),
        await _session_state(db, target_id),
        await _author_state(db, target_id),
        list(
            await db.scalars(select(DaemonRegistration.retire_reason).where(DaemonRegistration.owner_id == target_id))
        ),
        sorted(await db.execute(select(RoundAssignee.round_id, RoundAssignee.user_id))),
        await db.scalar(text('select count(*) from change')),
    )


@pytest.mark.parametrize(
    (
        'actor_role',
        'target_role',
        'self_disable',
        'target_status',
        'epoch',
        'requested',
        'assignees',
        'failure_point',
        'status',
        'code',
        'version',
    ),
    [pytest.param(*case, marks=pytest.mark.fresh_db) if case[7] is not None else case for case in _CASES['disable']],
)
async def test_disable_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    actor_role: str,
    target_role: str,
    *,
    self_disable: bool,
    target_status: str,
    epoch: int,
    requested: int,
    assignees: str | None,
    failure_point: str | None,
    status: int,
    code: str | None,
    version: int,
    now: datetime,
) -> None:
    """Exercise deactivation authority, refusal order, assignee handover and rollback."""
    async with isolated_db.begin() as db:
        target = await _account(
            db,
            role=target_role,
            status=target_status,
            epoch=epoch,
            existing=administrator if self_disable else None,
            now=now,
        )
        target_id = target.id if target is not None else uuid4()
        if target_role in ('admin', 'user'):
            assert target is not None
            await _seed_personal_key(db, target_id, now=now)
            await _seed_registration(db, target_id, now=now)
            issue_session(db, target, now=now)
        actor = await db.get_one(Account, administrator)
        if actor_role in ('restricted', 'user'):
            actor = await _account(
                db,
                role='user' if actor_role == 'user' else 'admin',
                password_state='consumed' if actor_role == 'restricted' else 'permanent',
                now=now,
            )
            assert actor is not None
        if actor_role == 'user':
            db.add(AccountPermission(account_id=actor.id, code='console.user.manage', effect='allow'))
        issued = issue_session(db, actor, now=now)
        if actor_role == 'revoked':
            await end_sessions(db, actor.id, now=now)
        actor_id = actor.id
        round_ids = (
            await _seed_rounds(db, assignees, administrator=administrator, target_id=target_id, now=now)
            if assignees
            else []
        )
        await db.flush()
        before = await _deactivation_state(db, target_id)
        await _arrange_account_fault(db, failure_point, 'account_disabled')

    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/disable',
            headers=actor_headers(actor_id) | session_cookie(issued.token),
            json={'expectedVersion': requested},
        )

    async with isolated_db() as db:
        recorded = {
            (row.event, row.outcome): row
            for row in await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
        }
        if code is not None:
            assert_contract_error(response, status, code)
            assert await _deactivation_state(db, target_id) == before
            assert (await db.get(Account, target_id) is None) == (target_role == 'missing')
            assert not [outcome for _, outcome in recorded if outcome == 'success']
            if status >= 500:
                assert not recorded
            elif actor_role == 'admin' and requested >= 1:
                rejected = recorded['account_disabled', 'rejected']
                assert (rejected.source, rejected.reason_code, rejected.details) == (
                    's13',
                    code,
                    {'actorRole': 'admin'},
                )
                assert (rejected.actor_id, rejected.subject_id) == (actor_id, target_id)
            return
        assert response.status_code == status
        current = await db.get_one(Account, target_id)
        assert (current.status, current.session_epoch) == ('disabled', version)
        # The password and the author key stay; the disabled account cannot use them.
        assert current.password_hash == before[0][1]
        assert await _author_state(db, target_id) == before[2]
        assert all(row[1] is not None for row in await _session_state(db, target_id))
        retired = select(DaemonRegistration.retire_reason).where(DaemonRegistration.owner_id == target_id)
        assert list(await db.scalars(retired)) == ['account_disabled']
        events = {('account_disabled', 'success'), ('daemon_revoked', 'success')}
        if assignees:
            open_round, finalized = round_ids
            events.add(('round_assignees_changed', 'success'))
            team = dict(list(await db.execute(select(RoundAssignee.round_id, RoundAssignee.user_id))))
            assert team == {open_round: administrator, finalized: target_id}
        assert set(recorded) == events
        success = recorded['account_disabled', 'success']
        assert (success.source, success.actor_id, success.subject_id) == ('s13', actor_id, target_id)


@pytest.mark.parametrize(('first', 'status', 'code'), _CASES['disable_races'])
async def test_disable_race_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    first: str,
    status: int,
    code: str,
    now: datetime,
) -> None:
    """Let another action commit after the request has been authorized but before it takes its locks."""
    async with isolated_db.begin() as db:
        root = await db.get_one(Account, administrator)
        root_headers = actor_headers(administrator) | session_cookie(issue_session(db, root, now=now).token)
        root_version = root.session_epoch
        target = await _account(db, role='admin', epoch=4, now=now)
        assert target is not None
        target_headers = actor_headers(target.id) | session_cookie(issue_session(db, target, now=now).token)
        target_id = target.id
        other = await _account(db, role='admin', now=now)
        assert other is not None
        other_headers = actor_headers(other.id) | session_cookie(issue_session(db, other, now=now).token)

    reset_body = {'expectedVersion': 4}
    change_body = {'currentPassword': PASSWORD, 'newPassword': NEW_PASSWORD}
    winners = {
        'other_admin_disables_target': ('POST', f'/users/{target_id}/disable', other_headers, reset_body),
        'target_password_reset': ('POST', f'/users/{target_id}/temporary-password', other_headers, reset_body),
        'target_changes_password': ('PUT', '/me/password', target_headers, change_body),
        'target_disables_actor': (
            'POST',
            f'/users/{administrator}/disable',
            target_headers,
            {'expectedVersion': root_version},
        ),
        'target_demotes_actor': ('PUT', f'/users/{administrator}/role', target_headers, {'role': 'user'}),
    }
    method, path, headers, body = winners[first]
    # Role changes and deactivations queue on the instance row too, so those go into the queue first.
    queued = first not in ('target_password_reset', 'target_changes_password')

    async with client_for_console() as client, asyncio.timeout(20):
        send_winner = client.request(method, API + path, headers=headers, json=body)
        winner = None
        async with isolated_db.begin() as db:
            await db.execute(text('select singleton from instance for update'))
            if queued:
                winner = asyncio.create_task(send_winner)
                await _wait_for_lock_waiters(isolated_db, 1)
            loser = asyncio.create_task(
                client.post(f'{API}/users/{target_id}/disable', headers=root_headers, json={'expectedVersion': 4})
            )
            await _wait_for_lock_waiters(isolated_db, 1 + queued)
            if winner is None:
                assert (await send_winner).is_success
        if winner is not None:
            assert (await winner).is_success
        response = await loser

    assert_contract_error(response, status, code)
    async with isolated_db() as db:
        rejected = (
            await db.scalars(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
        ).one()
        assert (rejected.event, rejected.outcome, rejected.reason_code) == ('account_disabled', 'rejected', code)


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
    now: datetime,
) -> None:
    """Count Unicode code points in both full and limited session HTTP password changes."""
    restricted = session_scope == 'restricted'
    async with isolated_db.begin() as db:
        actor = await _account(db, role='user', password_state='consumed' if restricted else 'permanent', now=now)
        assert actor is not None
        actor_id = actor.id
        token = issue_session(db, actor, now=now).token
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
    now: datetime,
) -> None:
    """Apply each scope's password format and reject replay with a revoked restricted session."""
    async with isolated_db.begin() as db:
        actor = await _account(
            db, role='user', password_state='consumed' if scope == 'password_change' else 'permanent', now=now
        )
        assert actor is not None
        _, actor.password_hash = prepare_account(ADMIN_EMAIL, 'Example2!')
        headers = actor_headers(actor.id) | session_cookie(issue_session(db, actor, now=now).token)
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


@pytest.mark.parametrize('expires_during_hash', [False, True], ids=['before-auth', 'before-write'])
async def test_restricted_password_change_rejects_exact_expiry(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    *,
    expires_during_hash: bool,
    now: datetime,
) -> None:
    """Reject at the exact temporary-password deadline before authentication or after hashing."""
    async with isolated_db.begin() as db:
        target = await _account(db, role='user', password_state='consumed', now=now)
        assert target is not None
        target.temporary_password_expires_at = now
        actor_id = target.id
        token = issue_session(db, target, now=now - timedelta(minutes=1)).token
        before = _fingerprint(target)

    current = now - timedelta(seconds=1) if expires_during_hash else now
    monkeypatch.setattr(sessions, 'now_utc', lambda: current)
    original_hash = passwords.hash_password

    async def hash_at_expiry(value: str) -> str:
        nonlocal current
        current = now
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
    now: datetime,
) -> None:
    """Reject an authenticated write if its exact session or permission disappears before locking."""
    async with isolated_db.begin() as db:
        actor = await db.get_one(Account, administrator)
        token = issue_session(db, actor, now=now).token
        await db.flush()
        session_id = await db.scalar(select(WebSession.id).where(WebSession.account_id == administrator))
        assert session_id is not None
        issue_session(db, actor, now=now)
        target = await _account(db, role='user', now=now)
        assert target is not None
        target_id = target.id
        before = _fingerprint(target)

    original_new_temporary = passwords.new_temporary

    async def prepare_after_revocation() -> tuple[str, str]:
        async with isolated_db.begin() as db:
            if removed == 'session':
                await sessions.revoke_session(db, session_id, now=now)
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
        rejected = await db.scalar(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
        assert rejected is not None
        assert (rejected.event, rejected.outcome, rejected.reason_code, rejected.details) == (
            'password_reset_admin',
            'rejected',
            code,
            {} if removed == 'session' else {'actorRole': 'admin'},
        )


@pytest.mark.parametrize(
    ('removed', 'status', 'code'), [('session', 401, 'SESSION_EXPIRED'), ('permission', 403, 'FORBIDDEN')]
)
async def test_reactivate_rechecks_authorized_actor_before_writing(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    removed: str,
    status: int,
    code: str,
    now: datetime,
) -> None:
    """Reject reactivation if its exact session or permission disappears before locking."""
    async with isolated_db.begin() as db:
        actor = await db.get_one(Account, administrator)
        token = issue_session(db, actor, now=now).token
        await db.flush()
        session_id = await db.scalar(select(WebSession.id).where(WebSession.account_id == administrator))
        assert session_id is not None
        issue_session(db, actor, now=now)
        target = await _account(db, role='user', status='disabled', epoch=4, now=now)
        assert target is not None
        target_id = target.id
        await _seed_personal_key(db, target_id, now=now)
        before = _fingerprint(target)
        before_authors = await _author_state(db, target_id)

    original_new_temporary = passwords.new_temporary

    async def prepare_after_revocation() -> tuple[str, str]:
        async with isolated_db.begin() as db:
            if removed == 'session':
                await sessions.revoke_session(db, session_id, now=now)
            else:
                db.add(AccountPermission(account_id=administrator, code='console.user.manage', effect='deny'))
        return await original_new_temporary()

    monkeypatch.setattr(passwords, 'new_temporary', prepare_after_revocation)
    async with client_for_console() as client:
        response = await client.post(
            f'{API}/users/{target_id}/reactivate',
            headers=actor_headers(administrator) | session_cookie(token),
            json={'expectedVersion': 4},
        )
    assert_contract_error(response, status, code)
    async with isolated_db() as db:
        assert _fingerprint(await db.get(Account, target_id)) == before
        assert await _author_state(db, target_id) == before_authors
