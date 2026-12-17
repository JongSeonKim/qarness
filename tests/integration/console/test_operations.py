import asyncio

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock, call
from uuid import UUID, uuid4

import httpx
import pytest
import yaml

from sqlalchemy import select, text, update

from backend.app.catalog.model import Project
from backend.app.console.api.v1.operations import views
from backend.app.console.schema.operations import AuditItem
from backend.app.release.service import checks
from backend.app.system.model import Audit, Installation
from backend.app.user.model import Account, AccountPermission, AccountProject
from backend.app.user.service import add_human
from backend.app.user.service.sessions import issue_session
from backend.core import installation, isolation_checks, registrar, system_checks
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

    from backend.app.release.domain.checks import Phase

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


@pytest.mark.parametrize(('subject', 'session', 'status'), _CASES['audit_access'])
async def test_audit_access_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    subject: str,
    session: str,
    status: int,
) -> None:
    """Require the instance-wide system permission even for people assigned to the audited project."""
    role = 'user' if subject == 'project_assignee' else subject
    permissions = [] if session == 'permission_denied' else ['console.system.read']
    async with isolated_db.begin() as db:
        token = await _audit_reader(db, role, session, permissions)
        if subject == 'project_assignee':
            project_id = uuid4()
            db.add(Project(id=project_id, project_key='QA', name='Permission fixture'))
            await db.flush()
            account_id = await db.scalar(select(Account.id).where(Account.email_norm == 'actor@example.org'))
            db.add(AccountProject(account_id=account_id, project_id=project_id))
            db.add(_event('project_access_changed', project_id=project_id, user_id=account_id))
    async with client_for_console() as client:
        result = await client.get(f'{API}/audit-events', headers=session_cookie(token))
    if status == 200:
        assert result.status_code == 200
        assert result.headers['cache-control'] == 'no-store'
    else:
        code = (
            'PASSWORD_CHANGE_REQUIRED'
            if session == 'password_change'
            else 'FORBIDDEN'
            if status == 403
            else 'SESSION_EXPIRED'
        )
        assert_contract_error(result, status, code)


@pytest.mark.parametrize(('params', 'include_cli', 'include_access'), _CASES['audit_filters'])
async def test_audit_filter_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    params: dict[str, str],
    *,
    include_cli: bool,
    include_access: bool,
) -> None:
    """Return exactly the rows selected by each filter combination in the contract."""
    audit_time = datetime(2026, 12, 17, 12, tzinfo=UTC)
    monkeypatch.setattr(views, 'datetime', SimpleNamespace(now=lambda tz: audit_time.astimezone(tz)))
    first, second = (AuditItem.model_validate(row) for row in _CASES['audit_rows'])
    async with isolated_db.begin() as db:
        for row in (first, second):
            db.add(Audit(**row.model_dump(), details={'fixture': 'private-metadata-sentinel'}))
    token = await _token(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/audit-events', params=params, headers=session_cookie(token))
    assert response.status_code == 200
    assert {row['id'] for row in response.json()['items']} == {
        str(row.id) for row, expected in ((first, include_cli), (second, include_access)) if expected
    }
    assert 'private-metadata-sentinel' not in response.text
    assert 'metadata' not in response.text


async def test_audit_default_period_and_retained_request_lookup(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default to the exact 720-hour window and allow request lookup across the full retention period."""
    now = datetime.now(UTC).replace(microsecond=0)
    monkeypatch.setattr(views, 'datetime', SimpleNamespace(now=lambda tz: now.astimezone(tz)))
    request = uuid4()
    start = now - timedelta(hours=720)
    async with isolated_db.begin() as db:
        db.add_all([
            _event(at=start - timedelta(microseconds=1), request_id=request),
            _event(at=start, request_id=request),
            _event(at=start + timedelta(microseconds=1), request_id=request),
            _event(at=now, request_id=request),
            _event(at=start - timedelta(days=3650), request_id=request),
        ])
    token = await _token(isolated_db, administrator)
    async with client_for_console() as client:
        recent = await client.get(f'{API}/audit-events', headers=session_cookie(token))
        retained = await client.get(
            f'{API}/audit-events', params={'requestId': str(request)}, headers=session_cookie(token)
        )
    assert [datetime.fromisoformat(row['at']) for row in recent.json()['items']] == [
        start + timedelta(microseconds=1),
        start,
    ]
    assert [datetime.fromisoformat(row['at']) for row in retained.json()['items']] == [
        start + timedelta(microseconds=1),
        start,
        start - timedelta(microseconds=1),
        start - timedelta(days=3650),
    ]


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
    """Share the injected storage client with readiness and reuse startup diagnostics across views."""
    token = await _token(isolated_db, administrator)
    evidence = installation.create_evidence_client(registrar.settings)
    assert evidence is not None
    factory = Mock()
    storage = AsyncMock(wraps=installation.check_evidence_storage)
    database = AsyncMock(wraps=system_checks.check_database)
    monkeypatch.setattr(installation, 'create_evidence_client', factory)
    monkeypatch.setattr(installation, 'check_evidence_storage', storage)
    monkeypatch.setattr(system_checks, 'check_database', database)
    app = registrar.register_app(evidence_client=evidence)
    clockwork = app.state.system_checks
    async with app.router.lifespan_context(app):
        async with asyncio.timeout(5):
            # Wait for the published snapshots, which are also what HTTP readers observe.
            while clockwork.storage is None or clockwork.database is None:  # ruff:ignore[async-busy-wait]
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            assert (await client.head('/ready')).status_code == 200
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
    factory.assert_not_called()
    assert storage.await_args_list == [call(evidence, registrar.settings.S3_BUCKET, registrar.settings.INSTANCE_ID)] * 6
    database.assert_awaited_once()


@pytest.mark.parametrize('phase', ['first', 'suppressed'])
async def test_isolation_events_are_hidden_from_s13(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], phase: Phase
) -> None:
    """Withhold internal isolation rows from the unfiltered list, lookup by ID, and public filters."""
    at = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=1)
    request_id = uuid4()
    row = checks.RejectionRecord(
        'legacy_cookie', request_id, at, at + timedelta(minutes=1), phase, at, 1 if phase == 'first' else None
    )
    assert await isolation_checks.store_rejections(isolated_db, registrar.settings.INSTANCE_ID, [row])
    headers = session_cookie(await _token(isolated_db, administrator))
    event = 'stack_isolation_rejected' if phase == 'first' else 'stack_isolation_suppressed'
    async with client_for_console() as client:
        url = f'{API}/audit-events'
        listing = await client.get(url, headers=headers)
        lookup = await client.get(url, headers=headers, params={'requestId': str(request_id)})
        filtered = await client.get(url, headers=headers, params={'event': event})
    assert listing.status_code == lookup.status_code == 200
    assert all(item['requestId'] != str(request_id) for item in listing.json()['items'])
    assert lookup.json()['items'] == []
    assert_contract_error(filtered, 422, 'INVALID_PAYLOAD')
