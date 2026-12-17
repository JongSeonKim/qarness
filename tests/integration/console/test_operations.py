import asyncio

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
import yaml

from sqlalchemy import text, update

from backend.app.catalog.model import Project
from backend.app.system.model import Audit, Installation
from backend.app.user.model import Account, AccountPermission
from backend.app.user.service import add_human
from backend.app.user.service.sessions import issue_session
from backend.core import registrar, system_checks
from backend.core.installation import EntryState
from tests.support.console_accounts import (
    API,
    ORIGIN,
    actor_headers,
    assert_contract_error,
    client_for_console,
    session_cookie,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'e05_operations.yaml').read_text(encoding='utf-8')
)
_AT = datetime.now(UTC) - timedelta(days=1)


async def _token(sessions: async_sessionmaker[AsyncSession], user_id: UUID) -> str:
    async with sessions.begin() as db:
        return issue_session(db, await db.get_one(Account, user_id), now=datetime.now(UTC)).token


async def _audit_reader(db: AsyncSession, role: str, session: str, permissions: list[str]) -> str:
    if session == 'none':
        return ''
    now = datetime.now(UTC)
    account_id = await add_human(
        db,
        email='actor@example.org',
        hashed_password='unused-fixture',
        role=role,
        temporary_until=now + timedelta(minutes=10) if session == 'password_change' else None,
    )
    account = await db.get_one(Account, account_id)
    cookie = issue_session(db, account, now=now)
    if not permissions and role == 'admin':
        db.add(AccountPermission(account_id=account_id, code='console.system.read', effect='deny'))
    if permissions and role == 'user':
        db.add(AccountPermission(account_id=account_id, code='console.system.read', effect='allow'))
    if session == 'inactive':
        account.status = 'disabled'
    if session == 'revoked':
        account.session_epoch += 1
    return cookie.token


@pytest.mark.parametrize('route', ['audit-events', 'system'])
@pytest.mark.parametrize(('entry', 'role', 'session', 'permissions', 'status', 'code'), _CASES['web_system_access'])
async def test_operations_permissions(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    entry: str,
    role: str,
    session: str,
    permissions: list[str],
    status: int,
    code: str,
) -> None:
    """Apply entry, active human session, role and effective permission checks to both views."""
    if entry != 'ready':
        monkeypatch.setattr(registrar.installation, 'read_entry_state', AsyncMock(return_value=EntryState(entry)))
    async with isolated_db.begin() as db:
        token = await _audit_reader(db, role, session, permissions)
    async with client_for_console() as client:
        result = await client.get(f'{API}/{route}', headers=session_cookie(token))
    if status == 200:
        assert result.status_code == 200
        assert result.headers['cache-control'] == 'no-store'
    else:
        assert_contract_error(result, status, code)


def _event(
    event: str = 'login',
    *,
    row_id: UUID | None = None,
    at: datetime = _AT,
    user_id: UUID | None = None,
    actor_id: UUID | None = None,
    project_id: UUID | None = None,
    request_id: UUID | None = None,
) -> Audit:
    return Audit(
        id=row_id or uuid4(),
        event=event,
        source='server_cli' if event == 'password_reset_cli' else 'web',
        subject_id=user_id,
        subject_type='user',
        actor_id=actor_id,
        project_id=project_id,
        request_id=request_id or uuid4(),
        outcome='success',
        at=at,
        details={'fixture': 'private-metadata-sentinel'},
    )


async def test_audit_filters_and_retained_request_lookup(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Combine exact AND filters, include either user association, and preserve older request history."""
    user, actor, project, request = uuid4(), uuid4(), uuid4(), uuid4()
    async with isolated_db.begin() as db:
        old = _event('password_reset_cli', at=_AT - timedelta(days=3650), user_id=user, request_id=request)
        cli_row = _event('password_reset_cli', user_id=user, request_id=request)
        matching = _event(
            'project_access_changed', actor_id=user, user_id=actor, project_id=project, request_id=request
        )
        other_scope = _event('project_access_changed', user_id=user, project_id=uuid4())
        edge = _event(at=_AT + timedelta(hours=1), user_id=user)
        db.add_all([old, cli_row, matching, other_scope, edge])
        old_id, cli_id, matched_id, other_id, edge_id = [
            str(row.id) for row in (old, cli_row, matching, other_scope, edge)
        ]
    token = await _token(isolated_db, administrator)

    async with client_for_console() as client:
        for params, expected in (
            ({}, {cli_id, matched_id, other_id, edge_id}),
            ({'userId': str(user), 'projectId': str(project), 'outcome': 'success'}, {matched_id}),
            ({'userId': str(actor)}, {matched_id}),
            ({'event': 'password_reset_cli', 'projectId': str(project)}, set()),
            ({'requestId': str(request)}, {old_id, cli_id, matched_id}),
            (
                {
                    'from': _AT.isoformat().replace('+00:00', 'Z'),
                    'to': (_AT + timedelta(hours=1)).isoformat().replace('+00:00', 'Z'),
                },
                {cli_id, matched_id, other_id},
            ),
        ):
            result = await client.get(f'{API}/audit-events', params=params, headers=session_cookie(token))
            assert result.status_code == 200
            assert {row['id'] for row in result.json()['items']} == expected
            assert 'private-metadata-sentinel' not in result.text
            assert 'metadata' not in result.text
            assert all(row['at'].endswith('Z') for row in result.json()['items'])


async def test_audit_database_failure_is_sanitized(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep database errors in the typed HTTP envelope when the audit query fails after the gate."""
    token = await _token(isolated_db, administrator)
    async with isolated_db.begin() as db:
        await db.execute(text('ALTER TABLE audit RENAME COLUMN reason_code TO private_fixture_detail'))

    async with client_for_console() as client:
        result = await client.get(f'{API}/audit-events', headers=session_cookie(token))

    assert_contract_error(result, 503, 'UNAVAILABLE')
    assert result.headers['cache-control'] == 'no-store'
    assert 'private_fixture_detail' not in result.text


async def test_account_creation_audits_assignments_separately(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Record one instance event and one exact-scope event for each assigned project."""
    first, second = uuid4(), uuid4()
    async with isolated_db.begin() as db:
        db.add_all([
            Project(id=first, project_key='AA', name='First'),
            Project(id=second, project_key='BB', name='Second'),
        ])
    cookies = session_cookie(await _token(isolated_db, administrator))
    async with client_for_console() as client:
        created = await client.post(
            f'{API}/users',
            headers=cookies | actor_headers(administrator),
            json={'email': 'assignee@example.org', 'projectIds': [str(first), str(second)]},
        )
        assert created.status_code == 201
        request = {'requestId': created.headers['x-request-id']}
        account = created.json()['userId']
        for query, expected in (
            (
                request,
                {
                    ('user_created', None),
                    ('project_access_changed', str(first)),
                    ('project_access_changed', str(second)),
                },
            ),
            (request | {'projectId': str(first)}, {('project_access_changed', str(first))}),
        ):
            result = await client.get(f'{API}/audit-events', params=query, headers=cookies)
            assert result.status_code == 200
            rows = result.json()['items']
            assert {(row['event'], row['projectId']) for row in rows} == expected
            assert all(row['actorId'] == str(administrator) and row['subjectId'] == account for row in rows)


@pytest.mark.parametrize(('days', 'status'), _CASES['audit_period'])
async def test_audit_period_vectors(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], days: int, status: int
) -> None:
    """Accept positive intervals up to ninety days."""
    token = await _token(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(
            f'{API}/audit-events',
            headers=session_cookie(token),
            params={
                'from': _AT.isoformat().replace('+00:00', 'Z'),
                'to': (_AT + timedelta(days=days)).isoformat().replace('+00:00', 'Z'),
            },
        )
        if status == 200:
            assert response.status_code == 200
        else:
            assert_contract_error(response, status, 'INVALID_PAYLOAD')


@pytest.mark.parametrize(
    'params',
    [
        {'from': '2026-12-16T00:00:00Z'},
        {'from': '2026-12-16T00:00:00+00:00', 'to': '2026-12-17T00:00:00Z'},
        {'event': 'nonsense'},
        {'limit': '1.0'},
        {'limit': '101'},
        {'requestId': 'not-a-uuid'},
        {'unknown': 'ignored'},
        [('limit', '50'), ('limit', '25')],
    ],
)
async def test_audit_rejects_invalid_filters(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], params: httpx.QueryParams
) -> None:
    """Reject unsupported fields, noncanonical times, malformed values and ambiguous duplicates."""
    token = await _token(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/audit-events', params=params, headers=session_cookie(token))
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')


@pytest.mark.parametrize(('change', 'status'), [*_CASES['audit_cursor'], ['tamper', 422]])
async def test_audit_cursors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    status: int,
) -> None:
    """Keep tied timestamps in UUID order and reject a mismatched or modified cursor."""
    first = UUID(int=2)
    second = UUID(int=1)
    async with isolated_db.begin() as db:
        db.add_all([_event(row_id=first), _event(row_id=second)])
    token = await _token(isolated_db, administrator)
    params = {'limit': '1'}
    async with client_for_console() as client:
        initial = await client.get(f'{API}/audit-events', params=params, headers=session_cookie(token))
        assert initial.status_code == 200
        assert initial.json()['items'][0]['id'] == str(first)
        cursor = initial.json()['nextCursor']
        assert isinstance(cursor, str)
        params['cursor'] = cursor
        if change == 'filters':
            params['event'] = 'login'
        elif change == 'limit':
            params['limit'] = '2'
        elif change == 'admin':
            async with isolated_db.begin() as db:
                token = await _audit_reader(db, 'admin', 'full', ['console.system.read'])
        elif change == 'instance':
            async with isolated_db.begin() as db:
                await db.execute(update(Installation).values(instance_id='qarness-web-ci-another'))
            monkeypatch.setattr(registrar.settings, 'INSTANCE_ID', 'qarness-web-ci-another')
            token = await _token(isolated_db, administrator)
        elif change == 'tamper':
            params['cursor'] = ('A' if cursor[0] != 'A' else 'B') + cursor[1:]
        else:
            async with isolated_db.begin() as db:
                db.add(_event(at=datetime.now(UTC)))
        result = await client.get(f'{API}/audit-events', params=params, headers=session_cookie(token))

    if status == 200:
        assert result.status_code == 200
        assert result.json()['items'][0]['id'] == str(second)
        assert result.json()['nextCursor'] is None
    else:
        assert_contract_error(result, status, 'INVALID_PAYLOAD')


async def test_audit_cursor_reauthorizes_after_permission_revocation(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Refuse a valid continuation once its original reader loses the permission."""
    token = await _token(isolated_db, administrator)
    async with isolated_db.begin() as db:
        db.add_all([_event(), _event()])
    async with client_for_console() as client:
        first = await client.get(f'{API}/audit-events', params={'limit': 1}, headers=session_cookie(token))
        assert first.status_code == 200 and first.json()['nextCursor']
        async with isolated_db.begin() as db:
            db.add(AccountPermission(account_id=administrator, code='console.system.read', effect='deny'))
        second = await client.get(
            f'{API}/audit-events',
            params={'limit': 1, 'cursor': first.json()['nextCursor']},
            headers=session_cookie(token),
        )
    assert_contract_error(second, 403, 'FORBIDDEN')


async def test_system_uses_startup_checks_across_tabs(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use the same real Postgres and storage inspection result across views and reloads."""
    token = await _token(isolated_db, administrator)
    app = registrar.register_app()
    clockwork = app.state.system_checks
    storage = AsyncMock(wraps=system_checks.check_storage)
    database = AsyncMock(wraps=system_checks.check_database)
    monkeypatch.setattr(system_checks, 'check_storage', storage)
    monkeypatch.setattr(system_checks, 'check_database', database)
    storage_ready, database_ready = asyncio.Event(), asyncio.Event()
    store_storage, store_database = clockwork._store_storage, clockwork._store_database

    def publish_storage(result: system_checks.CheckResult[None]) -> None:
        store_storage(result)
        storage_ready.set()

    def publish_database(result: system_checks.CheckResult[system_checks.DatabaseVersion]) -> None:
        store_database(result)
        database_ready.set()

    monkeypatch.setattr(clockwork, '_store_storage', publish_storage)
    monkeypatch.setattr(clockwork, '_store_database', publish_database)
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(5):
            await asyncio.gather(storage_ready.wait(), database_ready.wait())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            for _ in range(3):
                response = await client.get(f'{API}/system', headers=session_cookie(token))
                assert response.status_code == 200
                info = response.json()
                assert info['approvedReleases'] == []
                assert info['database']['status'] == 'connected'
                assert info['database']['schemaRevision'] == '0001'
                assert info['evidenceStorage']['status'] == 'connected'
                assert info['evidenceStorage']['usedBytes'] is None

            clockwork.storage = system_checks.CheckResult(datetime.now(UTC), None, 'access_denied')
            response = await client.get(f'{API}/system', headers=session_cookie(token))
            assert response.status_code == 200
            assert response.json()['evidenceStorage']['errorCode'] == 'access_denied'
            assert response.json()['database']['status'] == 'connected'
    storage.assert_awaited_once()
    database.assert_awaited_once()
