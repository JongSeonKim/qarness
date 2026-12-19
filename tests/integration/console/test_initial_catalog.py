import json

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from sqlalchemy import event, select, update

from backend.app.catalog.model import Project, ProjectDeletion, SutTarget
from backend.app.catalog.model import TestCaseTool as CaseTool
from backend.app.system.model import Audit
from backend.app.user.service import add_human
from backend.core.conf import settings
from tests.support.console_accounts import (
    API,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)

if TYPE_CHECKING:
    from pathlib import Path

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def test_project_prefix_and_sut_references(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Protect the prefix, reserve a deleted prefix and store versioned SUT references without secrets."""
    admin = await issue_session_headers(isolated_db, administrator)
    secret_version = uuid4()
    monkeypatch.setattr(settings, 'SUT_SECRET_DIRECTORY', tmp_path)
    monkeypatch.setattr(settings, 'SUT_SECRET_VERSIONS', {'QA_ACCOUNT': secret_version})
    async with isolated_db.begin() as db:
        db.add(
            ProjectDeletion(
                project_id=uuid4(),
                project_key='OLD',
                name='Reserved',
                deleted_user_id=administrator,
                deleted_time=datetime.now(UTC),
                counts={},
                evidence_bytes=0,
            )
        )
    async with client_for_console() as client:
        for key, code, status in [('OLD', 'PROJECT_KEY_TAKEN', 409), ('lower', 'INVALID_PAYLOAD', 422)]:
            result = await client.post(f'{API}/projects', headers=admin, json={'key': key, 'name': 'Example'})
            assert_contract_error(result, status, code)

        created = await client.post(f'{API}/projects', headers=admin, json={'key': 'QA', 'name': 'Example'})
        assert created.status_code == 201
        item = created.json()
        url = f'{API}/projects/{item["id"]}'
        assert_contract_error(
            await client.post(f'{API}/projects', headers=admin, json={'key': 'QA', 'name': 'Duplicate'}),
            409,
            'PROJECT_KEY_TAKEN',
        )
        assert_contract_error(
            await client.post(url, headers=admin, json={'name': 'Edited', 'key': 'NEW'}), 422, 'INVALID_PAYLOAD'
        )
        renamed = await client.post(url, headers=admin, json={'name': 'Edited'})
        assert (renamed.json()['key'], renamed.json()['name']) == ('QA', 'Edited')
        target = {'name': 'default', 'url': 'https://qa.example.org', 'kind': 'account'}
        body = {'expectedVersion': 0, 'targets': [target | {'testAccountRef': 'secret://QA_ACCOUNT'}]}
        invalid = await client.post(
            f'{url}/sut-targets',
            headers=admin,
            json={
                'expectedVersion': 0,
                'targets': [target | {'password': 'synthetic fixture'}],
            },
        )
        assert_contract_error(invalid, 422, 'INVALID_PAYLOAD')
        assert 'synthetic fixture' not in invalid.text
        request_url = f'{url}/sut-targets'
        assert_contract_error(await client.post(request_url, headers=admin, json=body), 422, 'INVALID_PAYLOAD')
        secret = tmp_path / f'sut_{secret_version}'
        metadata = {
            'instanceId': settings.INSTANCE_ID,
            'projectId': item['id'],
            'targetName': 'default',
            'url': target['url'],
            'kind': 'account',
            'version': str(secret_version),
            'credentials': {'username': 'synthetic-user', 'password': 'synthetic-password'},
        }
        for mismatch in (
            {'instanceId': 'foreign'},
            {'projectId': str(uuid4())},
            {'targetName': 'other'},
            {'url': target['url'] + '/'},
            {'kind': 'api_key'},
            {'version': str(uuid4())},
            {'credentials': {}},
        ):
            secret.write_text(json.dumps(metadata | mismatch))
            response = await client.post(request_url, headers=admin, json=body)
            assert_contract_error(response, 422, 'INVALID_PAYLOAD')
            assert 'synthetic-password' not in response.text
        secret.write_text(json.dumps(metadata))
        changed = await client.post(request_url, headers=admin, json=body)
        assert changed.status_code == 200 and changed.json()['version'] == 1
        assert_contract_error(await client.post(f'{url}/sut-targets', headers=admin, json=body), 409, 'STALE_REVISION')
        assert (await client.get(url, headers=admin)).json()['sutTargets'] == changed.json()
        same = await client.post(f'{url}/sut-targets', headers=admin, json=body | {'expectedVersion': 1})
        assert same.json() == changed.json()
        assert changed.json()['targets'][0]['testAccountRef'] == 'secret://QA_ACCOUNT'
        assert str(secret_version) not in changed.text and 'synthetic-password' not in changed.text
    async with isolated_db() as db:
        stored = (await db.scalars(select(SutTarget))).one()
        assert stored.test_account_ref == secret_version
        assert stored.test_account_name == 'QA_ACCOUNT'
        changed_audit = await db.scalar(select(Audit).where(Audit.request_id == UUID(changed.headers['x-request-id'])))
        assert changed_audit is not None
        assert (changed_audit.event, changed_audit.project_id, changed_audit.details) == (
            'project_updated',
            UUID(item['id']),
            {'actorRole': 'admin', 'projectName': 'Edited'},
        )
    rotated = uuid4()
    monkeypatch.setattr(settings, 'SUT_SECRET_VERSIONS', {'QA_ACCOUNT': rotated})
    (tmp_path / f'sut_{rotated}').write_text(json.dumps(metadata | {'version': str(rotated)}))
    async with client_for_console() as client:
        untouched = await client.get(url, headers=admin)
        assert untouched.json()['sutTargets']['version'] == 1
        changed = await client.post(request_url, headers=admin, json=body | {'expectedVersion': 1})
        assert changed.json()['version'] == 2
    async with isolated_db() as db:
        assert await db.scalar(select(SutTarget.test_account_ref)) == rotated


async def test_catalog_scope_and_revisions(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Cross project boundaries with indistinguishable 404s and preserve historical step identities."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email='builder@example.org', hashed_password='fixture', role='user')
    member = await issue_session_headers(isolated_db, member_id)
    case_input = {
        'name': 'Open homepage',
        'outlineMarkdown': 'Overview',
        'exclusiveRun': False,
        'steps': [{'title': 'See heading', 'bodyMarkdown': 'Match title'}],
    }
    tool_input = {
        'name': 'Inspect view',
        'purpose': 'Open the page',
        'requiresBrowserSession': True,
        'bodyMarkdown': 'Docs',
    }
    async with client_for_console() as client:
        assert (await client.get(f'{API}/projects', headers=member)).json() == []
        first, second = [
            (await client.post(f'{API}/projects', headers=admin, json={'key': key, 'name': key})).json()['id']
            for key in ('AA', 'BB')
        ]
        first_url, second_url = f'{API}/projects/{first}', f'{API}/projects/{second}'
        assert_contract_error(await client.get(first_url, headers=member), 404, 'NOT_FOUND')
        access = f'{API}/users/{member_id}/projects'
        assert (await client.put(access, headers=admin, json={'projectIds': [first]})).status_code == 204
        assert {row['id'] for row in (await client.get(f'{API}/projects', headers=member)).json()} == {first}
        assert_contract_error(await client.get(second_url, headers=member), 404, 'NOT_FOUND')

        created_tool = await client.post(f'{first_url}/tools', headers=member, json=tool_input)
        assert created_tool.status_code == 201
        tool_id = created_tool.json()['id']
        assert_contract_error(await client.get(f'{second_url}/tools/{tool_id}', headers=admin), 404, 'NOT_FOUND')
        assert_contract_error(
            await client.post(f'{second_url}/test-cases', headers=admin, json=case_input | {'toolIds': [tool_id]}),
            404,
            'NOT_FOUND',
        )
        case_body = case_input | {'toolIds': [tool_id]}
        created_case = await client.post(f'{first_url}/test-cases', headers=member, json=case_body)
        assert created_case.status_code == 201
        case = created_case.json()
        assert (case['key'], case['revision'], case['steps'][0]['stepNo']) == ('AA-001', 1, 1)
        case_url = f'{first_url}/test-cases/{case["id"]}'
        edit_tool = await client.put(
            f'{first_url}/tools/{tool_id}',
            headers=member,
            json=tool_input | {'expectedRevision': 1, 'purpose': 'New purpose'},
        )
        assert edit_tool.json()['revision'] == 2
        updated = await client.put(
            case_url,
            headers=member,
            json=case_body
            | {
                'expectedRevision': 1,
                'steps': [case['steps'][0] | {'title': 'Updated title'}, *case_input['steps']],
            },
        )
        assert updated.status_code == 200
        assert updated.json()['revision'] == 2
        assert [step['stepNo'] for step in updated.json()['steps']] == [1, 2]
        project_detail = await client.get(first_url, headers=member)
        assert project_detail.status_code == 200
        assert project_detail.json()['tcCount'] == 1
        renamed = await client.post(first_url, headers=admin, json={'name': 'Renamed project'})
        assert renamed.status_code == 200
        assert (renamed.json()['name'], renamed.json()['tcCount']) == ('Renamed project', 1)
        empty_project = await client.get(second_url, headers=admin)
        assert empty_project.status_code == 200
        assert empty_project.json()['tcCount'] == 0

        assert_contract_error(
            await client.put(case_url, headers=member, json=case_body | {'expectedRevision': 1}),
            409,
            'STALE_REVISION',
        )
        async with isolated_db.begin() as db:
            await db.execute(update(Project).where(Project.id == UUID(first)).values(retired_at=datetime.now(UTC)))
        removed = await client.put(access, headers=admin, json={'projectIds': []})
        assert removed.status_code == 204
        assert_contract_error(await client.get(case_url, headers=member), 404, 'NOT_FOUND')
    async with isolated_db() as db:
        pins = (await db.execute(select(CaseTool.revision, CaseTool.tool_revision).order_by(CaseTool.revision))).all()
        assert pins == [(1, 1), (2, 2)]
        removal = await db.scalar(select(Audit).where(Audit.request_id == UUID(removed.headers['x-request-id'])))
        assert removal is not None
        assert (removal.event, removal.project_id, removal.details) == (
            'project_access_changed',
            UUID(first),
            {'actorRole': 'admin', 'projectName': 'Renamed project'},
        )


async def test_disconnected_environment_has_no_current_or_required_version(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Omit connected-only versions from the initial environment response."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/me/daemon', headers=admin)

    assert response.status_code == 200
    payload = response.json()
    assert payload['connection'] == 'none'
    assert payload['installations'] == []
    assert {'environmentVersion', 'requiredVersion'}.isdisjoint(payload)


async def test_managed_project_list_includes_default_target_urls(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Include managed target addresses without leaking references or retired projects."""
    admin = await issue_session_headers(isolated_db, administrator)
    secret_version = uuid4()
    monkeypatch.setattr(settings, 'SUT_SECRET_DIRECTORY', tmp_path)
    monkeypatch.setattr(settings, 'SUT_SECRET_VERSIONS', {'QA_ACCOUNT': secret_version})
    async with client_for_console() as client:
        created = {}
        for key, name in [('NONE', 'A none'), ('ONE', 'B one'), ('TWO', 'C two'), ('OLD', 'D retired')]:
            response = await client.post(f'{API}/projects', headers=admin, json={'key': key, 'name': name})
            assert response.status_code == 201
            created[key] = response.json()['id']
        one_url = 'https://orders.example.invalid'
        (tmp_path / f'sut_{secret_version}').write_text(
            json.dumps({
                'instanceId': settings.INSTANCE_ID,
                'projectId': created['ONE'],
                'targetName': 'orders',
                'url': one_url,
                'kind': 'account',
                'version': str(secret_version),
                'credentials': {'username': 'synthetic-user', 'password': 'synthetic-password'},
            })
        )
        one_targets = await client.post(
            f'{API}/projects/{created["ONE"]}/sut-targets',
            headers=admin,
            json={
                'expectedVersion': 0,
                'targets': [
                    {
                        'name': 'orders',
                        'url': one_url,
                        'kind': 'account',
                        'testAccountRef': 'secret://QA_ACCOUNT',
                    }
                ],
            },
        )
        assert one_targets.status_code == 200
        two_targets = await client.post(
            f'{API}/projects/{created["TWO"]}/sut-targets',
            headers=admin,
            json={
                'expectedVersion': 0,
                'targets': [
                    {'name': 'payments', 'url': 'https://payments.example.invalid'},
                    {'name': 'orders', 'url': 'https://orders.example.invalid'},
                ],
            },
        )
        assert two_targets.status_code == 200
        async with isolated_db.begin() as db:
            await db.execute(update(Project).where(Project.id == created['OLD']).values(retired_at=datetime.now(UTC)))

        managed = await client.get(f'{API}/admin/projects', headers=admin)
        assert managed.status_code == 200
        rows = managed.json()
        assert [row['name'] for row in rows] == ['A none', 'B one', 'C two']
        assert rows[0]['defaultSutUrls'] is None
        assert rows[1]['defaultSutUrls'] == {'orders': one_url}
        assert rows[2]['defaultSutUrls'] == {
            'orders': 'https://orders.example.invalid',
            'payments': 'https://payments.example.invalid',
        }
        assert list(rows[2]['defaultSutUrls']) == ['orders', 'payments']
        assert all(set(row) == {'id', 'key', 'name', 'tcCount', 'defaultSutUrls'} for row in rows)
        assert 'QA_ACCOUNT' not in managed.text
        assert 'secret://' not in managed.text

        normal = await client.get(f'{API}/projects', headers=admin)
        assert normal.status_code == 200
        normal_rows = normal.json()
        assert {row['id'] for row in normal_rows} == {created['NONE'], created['ONE'], created['TWO']}
        assert all('defaultSutUrls' not in row for row in normal_rows)


async def test_managed_project_list_query_count_is_constant(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Read target addresses in a fixed number of queries as the project count grows."""
    from backend.database.db import async_engine

    admin = await issue_session_headers(isolated_db, administrator)

    async def count_queries(client: httpx.AsyncClient) -> tuple[int, list[dict]]:
        statements: list[str] = []

        def record(_connection: object, _cursor: object, statement: str, *_args: object) -> None:
            statements.append(statement)

        event.listen(async_engine.sync_engine, 'before_cursor_execute', record)
        try:
            response = await client.get(f'{API}/admin/projects', headers=admin)
        finally:
            event.remove(async_engine.sync_engine, 'before_cursor_execute', record)
        assert response.status_code == 200
        return len(statements), response.json()

    async with client_for_console() as client:

        async def add_project(key: str, targets: list[dict]) -> str:
            project = await client.post(f'{API}/projects', headers=admin, json={'key': key, 'name': f'Project {key}'})
            assert project.status_code == 201
            saved = await client.post(
                f'{API}/projects/{project.json()["id"]}/sut-targets',
                headers=admin,
                json={'expectedVersion': 0, 'targets': targets},
            )
            assert saved.status_code == 200
            return project.json()['id']

        one_target = [{'name': 'orders', 'url': 'https://orders.example.invalid'}]
        await add_project('AA', [*one_target, {'name': 'payments', 'url': 'https://payments.example.invalid'}])
        first_count, first_rows = await count_queries(client)
        assert len(first_rows) == 1
        await add_project('BB', one_target)
        await add_project('CC', one_target)
        second_count, second_rows = await count_queries(client)
        assert len(second_rows) == 3
        assert second_count == first_count
