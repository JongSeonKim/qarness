import asyncio

from datetime import UTC, datetime, timedelta
from io import BytesIO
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
from backend.app.console.api.v1.operations import audit as audit_route
from backend.app.console.schema.audit import AuditItem
from backend.app.execution.model.results import Artifact, Evidence
from backend.app.system.model import Audit, Instance
from backend.app.user.model import Account, AccountPermission, AccountProject, AccountRole
from backend.app.user.service import add_human
from backend.app.user.service.sessions import issue_session
from backend.core import registrar, storage, system_checks
from backend.core.entry_gate import EntryState
from tests.support.console_accounts import (
    ADMIN_EMAIL,
    API,
    ORIGIN,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
    session_cookie,
)
from tests.support.console_execution import app as app
from tests.support.console_execution import person as person
from tests.support.console_execution import project as project
from tests.support.execution_reports import granted_run

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

pytestmark = pytest.mark.integration
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'operations.yaml').read_text(encoding='utf-8')
)
_AT = datetime.now(UTC) - timedelta(days=1)
_USAGE_AT = datetime(2026, 12, 17, 3, 59, tzinfo=UTC)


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
        monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value=EntryState(entry)))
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
    monkeypatch.setattr(audit_route, 'datetime', SimpleNamespace(now=lambda tz: audit_time.astimezone(tz)))
    first, second = (AuditItem.model_validate(row) for row in _CASES['audit_rows'])
    async with isolated_db.begin() as db:
        for row in (first, second):
            db.add(
                Audit(
                    **row.model_dump(exclude={'actor_role', 'project_name'}),
                    details={'fixture': 'private-metadata-sentinel'},
                )
            )
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/audit-events', params=params, headers=headers)
    assert response.status_code == 200
    assert {row['id'] for row in response.json()['items']} == {
        str(row.id) for row, expected in ((first, include_cli), (second, include_access)) if expected
    }
    assert 'private-metadata-sentinel' not in response.text
    assert 'metadata' not in response.text


@pytest.mark.parametrize(('row', 'metadata', 'current', 'expected'), _CASES['audit_snapshots'])
async def test_audit_snapshot_vectors(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    row: dict[str, object],
    metadata: dict[str, object],
    current: dict[str, str],
    expected: list[str | None],
) -> None:
    """Return the stored role and project name instead of current account or project values."""
    item = AuditItem.model_validate(row)
    async with isolated_db.begin() as db:
        if 'actorRole' in current:
            assert item.actor_id is not None
            db.add(
                Account(
                    id=item.actor_id,
                    kind='human',
                    email_norm=f'{item.actor_id}@example.org',
                    password_hash='fixture',
                    status='active',
                )
            )
            db.add(AccountRole(account_id=item.actor_id, role=current['actorRole']))
        if 'projectName' in current:
            assert item.project_id is not None
            db.add(Project(id=item.project_id, project_key='QA', name=current['projectName']))
        db.add(Audit(**item.model_dump(exclude={'actor_role', 'project_name'}), details=metadata))
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/audit-events', params={'requestId': str(item.request_id)}, headers=headers)
    assert response.status_code == 200
    (entry,) = response.json()['items']
    assert [entry['actorRole'], entry['projectName']] == expected


async def test_audit_snapshot_survives_rename_and_self_role_change(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Capture project names and the actor's pre-change role at each event through the real API."""
    second_admin_email = 'second-admin@example.org'
    member_email = 'assignee@example.org'
    async with isolated_db.begin() as db:
        second_admin = await add_human(db, email=second_admin_email, hashed_password='fixture', role='admin')
        member = await add_human(db, email=member_email, hashed_password='fixture', role='user')
    first_admin = await issue_session_headers(isolated_db, administrator)
    observer = await issue_session_headers(isolated_db, second_admin)

    async with client_for_console() as client:
        created = await client.post(f'{API}/projects', headers=first_admin, json={'name': '옛 이름', 'key': 'QA'})
        assert created.status_code == 201
        project_id = created.json()['id']
        assigned = await client.put(
            f'{API}/users/{member}/projects',
            headers=first_admin,
            json={'expectedProjectIds': [], 'projectIds': [project_id]},
        )
        assert assigned.status_code == 204
        renamed = await client.post(f'{API}/projects/{project_id}', headers=first_admin, json={'name': '새 이름'})
        assert renamed.status_code == 200
        demoted = await client.put(f'{API}/users/{administrator}/role', headers=first_admin, json={'role': 'user'})
        assert demoted.status_code == 204

        writes = {
            'project_created': (created, '옛 이름'),
            'project_access_changed': (assigned, '옛 이름'),
            'project_updated': (renamed, '새 이름'),
            'role_changed': (demoted, None),
        }
        for event, (write, project_name) in writes.items():
            result = await client.get(
                f'{API}/audit-events',
                params={'requestId': write.headers['x-request-id']},
                headers=observer,
            )
            assert result.status_code == 200
            (entry,) = result.json()['items']
            assert (entry['event'], entry['actorId'], entry['actorRole']) == (
                event,
                str(administrator),
                'admin',
            )
            assert (entry['projectId'], entry['projectName']) == (
                None if project_name is None else project_id,
                project_name,
            )
            for email in (ADMIN_EMAIL, second_admin_email, member_email):
                assert email not in result.text

    request_ids = [UUID(write.headers['x-request-id']) for write, _ in writes.values()]
    expected_details = {
        'project_created': {'actorRole': 'admin', 'projectName': '옛 이름'},
        'project_access_changed': {'actorRole': 'admin', 'projectName': '옛 이름'},
        'project_updated': {'actorRole': 'admin', 'projectName': '새 이름'},
        'role_changed': {'actorRole': 'admin'},
    }
    async with isolated_db() as db:
        rows = {row.event: row for row in await db.scalars(select(Audit).where(Audit.request_id.in_(request_ids)))}
    assert set(rows) == set(expected_details)
    for event, row in rows.items():
        assert row.details == expected_details[event]
        for email in (ADMIN_EMAIL, second_admin_email, member_email):
            assert email not in str(row.details)


async def test_audit_default_period_and_retained_request_lookup(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default to the exact 720-hour window and allow request lookup across the full retention period."""
    now = datetime.now(UTC).replace(microsecond=0)
    monkeypatch.setattr(audit_route, 'datetime', SimpleNamespace(now=lambda tz: now.astimezone(tz)))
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
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        recent = await client.get(f'{API}/audit-events', headers=headers)
        retained = await client.get(f'{API}/audit-events', params={'requestId': str(request)}, headers=headers)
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


@pytest.mark.fresh_db
async def test_audit_database_failure_is_sanitized(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep database errors in the typed HTTP envelope when the audit query fails after the gate."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        await db.execute(text('ALTER TABLE audit RENAME COLUMN reason_code TO private_fixture_detail'))

    async with client_for_console() as client:
        result = await client.get(f'{API}/audit-events', headers=headers)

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
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        created = await client.post(
            f'{API}/users',
            headers=headers,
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
            result = await client.get(f'{API}/audit-events', params=query, headers=headers)
            assert result.status_code == 200
            rows = result.json()['items']
            assert {(row['event'], row['projectId']) for row in rows} == expected
            assert all(row['actorId'] == str(administrator) and row['subjectId'] == account for row in rows)
    async with isolated_db() as db:
        rows = list(await db.scalars(select(Audit).where(Audit.request_id == UUID(created.headers['x-request-id']))))
    assert {(row.event, row.project_id): row.details for row in rows} == {
        ('user_created', None): {'actorRole': 'admin'},
        ('project_access_changed', first): {'actorRole': 'admin', 'projectName': 'First'},
        ('project_access_changed', second): {'actorRole': 'admin', 'projectName': 'Second'},
    }


@pytest.mark.parametrize(('days', 'status'), _CASES['audit_period'])
async def test_audit_period_vectors(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], days: int, status: int
) -> None:
    """Accept positive intervals up to ninety days."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(
            f'{API}/audit-events',
            headers=headers,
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
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/audit-events', params=params, headers=headers)
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')


@pytest.mark.parametrize(
    ('change', 'status'),
    [
        pytest.param(change, status, marks=pytest.mark.fresh_db) if change == 'instance' else (change, status)
        for change, status in [*_CASES['audit_cursor'], ['tamper', 422]]
    ],
)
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
    headers = await issue_session_headers(isolated_db, administrator)
    params = {'limit': '1'}
    async with client_for_console() as client:
        initial = await client.get(f'{API}/audit-events', params=params, headers=headers)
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
                headers = session_cookie(await _audit_reader(db, 'admin', 'full', ['console.system.read']))
        elif change == 'instance':
            async with isolated_db.begin() as db:
                await db.execute(update(Instance).values(instance_id='qarness-web-ci-another'))
            monkeypatch.setattr(registrar.settings, 'INSTANCE_ID', 'qarness-web-ci-another')
            headers = await issue_session_headers(isolated_db, administrator)
        elif change == 'tamper':
            params['cursor'] = ('A' if cursor[0] != 'A' else 'B') + cursor[1:]
        else:
            async with isolated_db.begin() as db:
                db.add(_event(at=datetime.now(UTC)))
        if change == 'instance':
            evidence = Mock()
            evidence.get_object.side_effect = lambda **_: {'Body': BytesIO(registrar.settings.INSTANCE_ID.encode())}
            other_app = registrar.register_app(evidence_client=evidence)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=other_app), base_url=ORIGIN) as other:
                result = await other.get(f'{API}/audit-events', params=params, headers=headers)
        else:
            result = await client.get(f'{API}/audit-events', params=params, headers=headers)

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
    headers = await issue_session_headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        db.add_all([_event(), _event()])
    async with client_for_console() as client:
        first = await client.get(f'{API}/audit-events', params={'limit': 1}, headers=headers)
        assert first.status_code == 200 and first.json()['nextCursor']
        async with isolated_db.begin() as db:
            db.add(AccountPermission(account_id=administrator, code='console.system.read', effect='deny'))
        second = await client.get(
            f'{API}/audit-events',
            params={'limit': 1, 'cursor': first.json()['nextCursor']},
            headers=headers,
        )
    assert_contract_error(second, 403, 'FORBIDDEN')


@pytest.mark.parametrize(('rows', 'used_bytes', 'last_second'), _CASES['web_system_usage'])
async def test_system_uses_startup_checks_across_tabs(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    person: Person,
    project: UUID,
    rows: list[tuple[str, int, int, str]] | None,
    used_bytes: int | None,
    last_second: int | None,
) -> None:
    """Publish retained evidence usage through the cached storage check."""
    headers = await issue_session_headers(isolated_db, administrator)
    if rows:
        _, given = await granted_run(person, project)
        async with isolated_db.begin() as db:
            for key, size, second, state in rows:
                if state in ('committed', 'deleted') and size > 0:
                    original = Evidence(
                        id=uuid4(),
                        run_id=UUID(given['attempt_id']),
                        step_id='1',
                        artifact_id=key,
                        object_key=f'evidence/{key}',
                        bytes=size,
                        sha256=b'0' * 32,
                        registered_at=_USAGE_AT + timedelta(seconds=second),
                    )
                    db.add(original)
                    if state == 'deleted':
                        await db.flush()
                        await db.delete(original)
                elif state in ('pending', 'quarantined') or (state == 'committed' and size == 0):
                    # The receiver treats an empty upload as missing and never registers it.
                    db.add(
                        Artifact(
                            job_id=UUID(given['task_id']),
                            assignment_no=1,
                            artifact_id=key,
                            step_id='1',
                            state={'pending': 'uploading', 'quarantined': 'quarantined', 'committed': 'missing'}[state],
                            size=size if state == 'pending' else None,
                            reason={'quarantined': 'named_secret', 'committed': 'empty'}.get(state),
                        )
                    )
    expected_last = (
        (_USAGE_AT + timedelta(seconds=last_second)).isoformat().replace('+00:00', 'Z')
        if last_second is not None and used_bytes != 0
        else None
    )
    evidence = storage.create_evidence_client(registrar.settings)
    assert evidence is not None
    factory = Mock()
    storage_probe = AsyncMock(wraps=storage.check_evidence_storage)
    database = AsyncMock(wraps=system_checks.check_database)
    usage = AsyncMock(wraps=system_checks.check_evidence_usage)
    if rows is None:
        usage.side_effect = RuntimeError('aggregate unavailable')
    monkeypatch.setattr(storage, 'create_evidence_client', factory)
    monkeypatch.setattr(storage, 'check_evidence_storage', storage_probe)
    monkeypatch.setattr(system_checks, 'check_database', database)
    monkeypatch.setattr(system_checks, 'check_evidence_usage', usage)
    checked_app = registrar.register_app(evidence_client=evidence)
    clockwork = checked_app.state.system_context.checks
    async with checked_app.router.lifespan_context(checked_app):
        async with asyncio.timeout(5):
            # Wait for the published snapshots, which are also what HTTP readers observe.
            while clockwork.storage is None or clockwork.database is None:  # ruff:ignore[async-busy-wait]
                await asyncio.sleep(0.01)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=checked_app), base_url=ORIGIN) as client:
            assert (await client.head('/ready')).status_code == 200
            for _ in range(3):
                response = await client.get(f'{API}/system', headers=headers)
                assert response.status_code == 200
                info = response.json()
                assert info['database']['status'] == 'connected'
                assert info['database']['schemaRevision'] == '0001'
                assert info['evidenceStorage']['status'] == 'connected'
                assert info['evidenceStorage']['usedBytes'] == used_bytes
                assert info['evidenceStorage']['lastWriteAt'] == expected_last

            clockwork.storage = system_checks.CheckResult(datetime.now(UTC), clockwork.storage.value, 'access_denied')
            response = await client.get(f'{API}/system', headers=headers)
            assert response.status_code == 200
            assert response.json()['evidenceStorage']['errorCode'] == 'access_denied'
            assert response.json()['evidenceStorage']['usedBytes'] is None
            assert response.json()['evidenceStorage']['lastWriteAt'] is None
            assert response.json()['database']['status'] == 'connected'
    factory.assert_not_called()
    assert (
        storage_probe.await_args_list
        # The startup check and readiness read the marker; the console requests reuse that success.
        == [call(evidence, registrar.settings.S3_BUCKET, registrar.settings.INSTANCE_ID)] * 2
    )
    database.assert_awaited_once()
    usage.assert_awaited_once()
