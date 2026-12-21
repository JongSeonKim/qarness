import asyncio
import json

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from sqlalchemy import event, select, text, update
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.model import Project, ProjectDeletion, SutTarget
from backend.app.catalog.model import TestCase as CaseHead
from backend.app.catalog.model import TestCaseRevision as CaseRevision
from backend.app.catalog.model import TestCaseTool as CaseTool
from backend.app.system.model import Audit
from backend.app.user.service import add_human
from backend.core.conf import settings
from tests.support.catalog_contract import CASES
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
        hidden = await client.post(f'{second_url}/test-cases', headers=admin, json=case_input | {'category': 'Private'})
        for suffix in ('', '/' + hidden.json()['id']):
            denied = await client.get(f'{second_url}/test-cases{suffix}', headers=member)
            assert_contract_error(denied, 404, 'NOT_FOUND')
            assert 'Private' not in denied.text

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


async def _count_queries(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> tuple[int, list[dict]]:
    """Read a console URL while counting executed SQL statements."""
    from backend.database.db import async_engine

    statements: list[str] = []

    def record(_connection: object, _cursor: object, statement: str, *_args: object) -> None:
        statements.append(statement)

    event.listen(async_engine.sync_engine, 'before_cursor_execute', record)
    try:
        response = await client.get(url, headers=headers)
    finally:
        event.remove(async_engine.sync_engine, 'before_cursor_execute', record)
    assert response.status_code == 200
    return len(statements), response.json()


async def test_managed_project_list_query_count_is_constant(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Read target addresses in a fixed number of queries as the project count grows."""
    admin = await issue_session_headers(isolated_db, administrator)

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
        first_count, first_rows = await _count_queries(client, f'{API}/admin/projects', admin)
        assert len(first_rows) == 1
        await add_project('BB', one_target)
        await add_project('CC', one_target)
        second_count, second_rows = await _count_queries(client, f'{API}/admin/projects', admin)
        assert len(second_rows) == 3
        assert second_count == first_count


def _assert_catalog_lists(
    fixture: dict,
    stored: dict[str, tuple[int, datetime]],
    case_rows: list[dict],
    tool_rows: list[dict],
    other_case_rows: list[dict],
    other_tool_rows: list[dict],
) -> None:
    """Compare both project lists with fixture rows and stored timestamps."""
    revisions = fixture['revisions']
    tool_names = fixture['tool_names']
    assert [row['key'] for row in case_rows] == sorted(stored)
    by_key = {row['key']: row for row in case_rows}
    expected_cases = {
        tc_key: (name, revision)
        for project, tc_key, name, revision, head, _at, _references in revisions
        if project == fixture['project'] and revision == head
    }
    for key, (revision, created_at) in stored.items():
        row = by_key[key]
        assert set(row) == {'id', 'key', 'name', 'revision', 'tools', 'updatedAt', 'category'}
        assert (row['name'], row['revision']) == expected_cases[key]
        assert row['revision'] == revision
        assert row['updatedAt'].endswith('Z')
        assert datetime.fromisoformat(row['updatedAt']) == created_at
        assert all(set(tool) == {'id', 'name'} for tool in row['tools'])
    for key, (at, names) in fixture['visible'].items():
        assert by_key[key]['updatedAt'] == at
        assert [tool['name'] for tool in by_key[key]['tools']] == names

    symbols_by_project: dict[str, set[str]] = {}
    for project, _tc_key, _name, _revision, _head, _at, references in revisions:
        symbols_by_project.setdefault(project, set()).update(symbol for symbol, _ in references)
    expected_tool_counts = {
        tool_names[symbol][max(tool_names[symbol])]: fixture['counts'][symbol]
        for symbol in symbols_by_project[fixture['project']]
    }
    assert {row['name']: row['usedByTcCount'] for row in tool_rows} == expected_tool_counts
    assert [row['name'] for row in tool_rows] == sorted(expected_tool_counts)
    for row in tool_rows:
        assert set(row) == {
            'id',
            'key',
            'name',
            'revision',
            'purpose',
            'requiresBrowserSession',
            'bodyMarkdown',
            'usedByTcCount',
        }
    assert [row['key'] for row in other_case_rows] == ['QB-001']
    assert [(row['name'], row['usedByTcCount']) for row in other_tool_rows] == [('외부', 1)]


async def test_catalog_lists_follow_contract_fixture(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Serve fixture list rows with pinned tool names, project scope and database timestamps."""
    fixture = CASES['catalog_lists']
    admin = await issue_session_headers(isolated_db, administrator)
    revisions = fixture['revisions']
    tool_names = fixture['tool_names']
    project_ids: dict[str, str] = {}
    tool_ids: dict[tuple[str, str], str] = {}
    tool_revisions: dict[tuple[str, str], int] = {}
    case_ids: dict[tuple[str, str], str] = {}
    case_revisions: dict[tuple[str, str], int] = {}

    def case_body(name: str, tool_ids_for_case: list[str]) -> dict:
        return {
            'name': name,
            'outlineMarkdown': '',
            'exclusiveRun': False,
            'steps': [{'title': '열기', 'bodyMarkdown': '연다.'}],
            'toolIds': tool_ids_for_case,
        }

    def tool_body(name: str) -> dict:
        return {
            'name': name,
            'purpose': '용도',
            'requiresBrowserSession': False,
            'bodyMarkdown': f'{name} 방법',
        }

    async def ensure_tool(client: httpx.AsyncClient, project_label: str, symbol: str, revision: int) -> str:
        key = (project_label, symbol)
        if key not in tool_ids:
            created = await client.post(
                f'{API}/projects/{project_ids[project_label]}/tools',
                headers=admin,
                json=tool_body(tool_names[symbol][1]),
            )
            assert created.status_code == 201
            tool_ids[key] = created.json()['id']
            tool_revisions[key] = 1
        while tool_revisions[key] < revision:
            next_revision = tool_revisions[key] + 1
            updated = await client.put(
                f'{API}/projects/{project_ids[project_label]}/tools/{tool_ids[key]}',
                headers=admin,
                json=tool_body(tool_names[symbol][next_revision]) | {'expectedRevision': next_revision - 1},
            )
            assert updated.status_code == 200
            tool_revisions[key] = updated.json()['revision']
        return tool_ids[key]

    async with client_for_console() as client:
        for project_label, tc_key, name, revision, _head, _at, references in revisions:
            if project_label not in project_ids:
                project_key = tc_key.split('-', 1)[0]
                created_project = await client.post(
                    f'{API}/projects', headers=admin, json={'key': project_key, 'name': f'Project {project_label}'}
                )
                assert created_project.status_code == 201
                project_ids[project_label] = created_project.json()['id']
            referenced_ids = [
                await ensure_tool(client, project_label, symbol, tool_revision) for symbol, tool_revision in references
            ]
            case_key = (project_label, tc_key)
            body = case_body(name, referenced_ids)
            if case_key not in case_ids:
                created_case = await client.post(
                    f'{API}/projects/{project_ids[project_label]}/test-cases', headers=admin, json=body
                )
                assert created_case.status_code == 201
                assert created_case.json()['key'] == tc_key
                case_ids[case_key] = created_case.json()['id']
                case_revisions[case_key] = created_case.json()['revision']
            else:
                body['steps'] = [body['steps'][0] | {'stepNo': 1}]
                updated_case = await client.put(
                    f'{API}/projects/{project_ids[project_label]}/test-cases/{case_ids[case_key]}',
                    headers=admin,
                    json=body | {'expectedRevision': case_revisions[case_key]},
                )
                assert updated_case.status_code == 200
                case_revisions[case_key] = updated_case.json()['revision']
            assert case_revisions[case_key] == revision

        async with isolated_db.begin() as db:
            for project_label, tc_key, _name, revision, _head, at, _references in revisions:
                await db.execute(
                    update(CaseRevision)
                    .where(
                        CaseRevision.tc_id == UUID(case_ids[project_label, tc_key]),
                        CaseRevision.revision == revision,
                    )
                    .values(created_at=datetime.fromisoformat(at))
                )

        project_a = project_ids[fixture['project']]
        cases_response = await client.get(f'{API}/projects/{project_a}/test-cases', headers=admin)
        tools_response = await client.get(f'{API}/projects/{project_a}/tools', headers=admin)
        other_project = next(label for label in project_ids if label != fixture['project'])
        other_cases = await client.get(f'{API}/projects/{project_ids[other_project]}/test-cases', headers=admin)
        other_tools = await client.get(f'{API}/projects/{project_ids[other_project]}/tools', headers=admin)

    assert cases_response.status_code == 200
    assert tools_response.status_code == 200
    assert other_cases.status_code == other_tools.status_code == 200
    async with isolated_db() as db:
        stored_rows = await db.execute(
            select(CaseHead.key, CaseRevision.revision, CaseRevision.created_at)
            .join(
                CaseRevision,
                (CaseRevision.tc_id == CaseHead.id) & (CaseRevision.revision == CaseHead.head_revision),
            )
            .where(CaseHead.project_id == UUID(project_a))
            .order_by(CaseHead.key, CaseHead.id)
        )
        stored = {key: (revision, created_at) for key, revision, created_at in stored_rows}
    _assert_catalog_lists(
        fixture,
        stored,
        cases_response.json(),
        tools_response.json(),
        other_cases.json(),
        other_tools.json(),
    )


async def test_catalog_case_updated_at_survives_unchanged_save_and_tool_edit(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep the stored TC revision timestamp across a no-op save and a referenced Tool edit."""
    admin = await issue_session_headers(isolated_db, administrator)
    tool_input = {
        'name': '검색',
        'purpose': '목록 조회',
        'requiresBrowserSession': True,
        'bodyMarkdown': '조회한다.',
    }
    case_input = {
        'name': '확인',
        'outlineMarkdown': '',
        'exclusiveRun': False,
        'steps': [{'title': '열기', 'bodyMarkdown': '연다.'}],
    }
    async with client_for_console() as client:
        project_id = (await client.post(f'{API}/projects', headers=admin, json={'key': 'QA', 'name': 'QA'})).json()[
            'id'
        ]
        root = f'{API}/projects/{project_id}'
        tool_id = (await client.post(f'{root}/tools', headers=admin, json=tool_input)).json()['id']
        case_id = (
            await client.post(f'{root}/test-cases', headers=admin, json=case_input | {'toolIds': [tool_id]})
        ).json()['id']
    async with isolated_db.begin() as db:
        await db.execute(
            update(CaseRevision)
            .where(CaseRevision.tc_id == UUID(case_id))
            .values(created_at=datetime(2026, 12, 16, 3, 0, tzinfo=UTC))
        )
    async with client_for_console() as client:
        root = f'{API}/projects/{project_id}'
        initial = await client.get(f'{root}/test-cases', headers=admin)
        assert initial.json()[0]['updatedAt'] == '2026-12-16T03:00:00Z'
        same = await client.put(
            f'{root}/test-cases/{case_id}',
            headers=admin,
            json=case_input
            | {'toolIds': [tool_id], 'steps': [case_input['steps'][0] | {'stepNo': 1}], 'expectedRevision': 1},
        )
        assert (same.status_code, same.json()['revision']) == (200, 1)
        edited_tool = await client.put(
            f'{root}/tools/{tool_id}',
            headers=admin,
            json=tool_input | {'name': '찾기', 'expectedRevision': 1},
        )
        assert (edited_tool.status_code, edited_tool.json()['revision']) == (200, 2)
        listed = await client.get(f'{root}/test-cases', headers=admin)
        row = listed.json()[0]
        assert row['revision'] == 1
        assert row['updatedAt'] == '2026-12-16T03:00:00Z'
        assert row['tools'] == [{'id': tool_id, 'name': '검색'}]


async def test_catalog_list_query_count_is_constant(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Read both catalog lists in a fixed number of queries as the item count grows."""
    admin = await issue_session_headers(isolated_db, administrator)
    tool_input = {
        'name': '검색',
        'purpose': '목록 조회',
        'requiresBrowserSession': False,
        'bodyMarkdown': '조회한다.',
    }
    case_input = {
        'name': '확인',
        'outlineMarkdown': '',
        'exclusiveRun': False,
        'steps': [{'title': '열기', 'bodyMarkdown': '연다.'}],
    }

    async with client_for_console() as client:
        project_id = (await client.post(f'{API}/projects', headers=admin, json={'key': 'QA', 'name': 'QA'})).json()[
            'id'
        ]
        root = f'{API}/projects/{project_id}'
        first_tool = (await client.post(f'{root}/tools', headers=admin, json=tool_input)).json()['id']
        created = await client.post(f'{root}/test-cases', headers=admin, json=case_input | {'toolIds': [first_tool]})
        assert created.status_code == 201

        one_case_count, one_cases = await _count_queries(client, f'{root}/test-cases', admin)
        one_tool_count, one_tools = await _count_queries(client, f'{root}/tools', admin)
        assert (len(one_cases), len(one_tools)) == (1, 1)

        second_tool = (await client.post(f'{root}/tools', headers=admin, json=tool_input | {'name': '확인'})).json()[
            'id'
        ]
        third_tool = (await client.post(f'{root}/tools', headers=admin, json=tool_input | {'name': '저장'})).json()[
            'id'
        ]
        for name, tool_ids in [('두 번째', [second_tool, third_tool]), ('세 번째', [first_tool])]:
            created = await client.post(
                f'{root}/test-cases', headers=admin, json=case_input | {'name': name, 'toolIds': tool_ids}
            )
            assert created.status_code == 201

        many_case_count, many_cases = await _count_queries(client, f'{root}/test-cases', admin)
        many_tool_count, many_tools = await _count_queries(client, f'{root}/tools', admin)
        assert (len(many_cases), len(many_tools)) == (3, 3)
        second_case = next(row for row in many_cases if row['name'] == '두 번째')
        assert second_case['tools'] == [
            {'id': third_tool, 'name': '저장'},
            {'id': second_tool, 'name': '확인'},
        ]
        assert many_case_count == one_case_count
        assert many_tool_count == one_tool_count


async def test_category_versions_and_races(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Race two writers behind a project lock, then compare current and historical categories."""
    admin = await issue_session_headers(isolated_db, administrator)
    body = {
        'name': '확인',
        'exclusiveRun': False,
        'outlineMarkdown': '',
        'steps': [{'title': '열기', 'bodyMarkdown': ''}],
    }
    async with client_for_console() as client:

        async def create_project(key: str) -> str:
            project = await client.post(f'{API}/projects', headers=admin, json={'key': key, 'name': key})
            return project.json()['id']

        project_id = await create_project('QA')
        root = f'{API}/projects/{project_id}/test-cases'
        outside = f'{API}/projects/{await create_project("QB")}/test-cases'
        other = await client.post(outside, headers=admin, json=body | {'category': 'Qa 도구'})
        assert other.status_code == 201
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            async with isolated_db.begin() as lock:
                await lock.execute(select(Project).where(Project.id == UUID(project_id)).with_for_update())
                pid = await lock.scalar(text('select pg_backend_pid()'))
                requests = [
                    group.create_task(client.post(root, headers=admin, json=body | {'category': value}))
                    for value in (' QA  도구 ', 'qa 도구')
                ]
                while True:
                    if await lock.scalar(
                        text(
                            'select exists(select from pg_locks where not granted '
                            'and :pid = any(pg_blocking_pids(pid)))'
                        ),
                        {'pid': pid},
                    ):
                        break
                    await asyncio.sleep(0.01)
        one, two = [task.result().json() for task in requests]
        assert one['category'] == two['category'] and one['category'] in ('QA 도구', 'qa 도구')
        assert [row['category'] for row in (await client.get(outside, headers=admin)).json()] == ['Qa 도구']
        url = f'{root}/{one["id"]}'
        edit = body | {'steps': one['steps'], 'expectedRevision': 1}
        for patch in ({}, {'category': 'qA 도구'}):
            assert (await client.put(url, headers=admin, json=edit | patch)).json() == one
        for bad in ('가' * 51, 'a\x00', [], 123):
            assert_contract_error(
                await client.put(url, headers=admin, json=edit | {'category': bad}), 422, 'INVALID_PAYLOAD'
            )
        changed = await client.put(url, headers=admin, json=edit | {'category': '  ' + '가' * 50 + '  '})
        assert changed.json()['category'] == '가' * 50
        assert_contract_error(
            await client.put(url, headers=admin, json=edit | {'category': None}), 409, 'STALE_REVISION'
        )
        removed = await client.put(url, headers=admin, json=edit | {'category': '  ', 'expectedRevision': 2})
        assert removed.json()['category'] is None and removed.json()['revision'] == 3
        assert (await client.get(url + '?rev=2', headers=admin)).json()['category'] == '가' * 50
        assert {row['category'] for row in (await client.get(root, headers=admin)).json()} == {None, one['category']}
    with pytest.raises(IntegrityError, match='ck_tc_revision_category'):
        async with isolated_db.begin() as db:
            # Check category length independently of HTTP validation.
            await db.execute(update(CaseRevision).values(category=''))


@pytest.mark.parametrize(('current', 'fields', 'expected', 'changed'), CASES['case_categories'])
async def test_case_categories(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    current: str | None,
    fields: dict[str, str | None],
    expected: str | None,
    *,
    changed: bool,
) -> None:
    """Apply the category vectors against a project with an active spelling."""
    headers = await issue_session_headers(isolated_db, administrator)
    body = {
        'name': '확인',
        'exclusiveRun': False,
        'outlineMarkdown': '',
        'steps': [{'title': '열기', 'bodyMarkdown': ''}],
    }
    async with client_for_console() as client:
        project = await client.post(f'{API}/projects', headers=headers, json={'key': 'QA', 'name': 'QA'})
        root = f'{API}/projects/{project.json()["id"]}/test-cases'
        active = await client.post(root, headers=headers, json=body | {'category': 'QA 도구'})
        assert active.status_code == 201
        created = (await client.post(root, headers=headers, json=body | {'category': current})).json()
        edit = body | {'steps': created['steps'], 'expectedRevision': 1} | fields
        response = await client.put(f'{root}/{created["id"]}', headers=headers, json=edit)
        assert response.status_code == 200
        assert response.json()['category'] == expected
        assert response.json()['revision'] == (2 if changed else 1)
