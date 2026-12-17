from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from backend.app.catalog.model import ProjectDeletion
from backend.app.user.model import Account
from backend.app.user.service import add_human
from backend.app.user.service.sessions import issue_session
from tests.support.console_accounts import API, actor_headers, assert_contract_error, client_for_console, session_cookie

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def _headers(sessions: async_sessionmaker[AsyncSession], user_id: UUID) -> dict[str, str]:
    async with sessions.begin() as db:
        token = issue_session(db, await db.get_one(Account, user_id), now=datetime.now(UTC)).token
    return session_cookie(token) | actor_headers(user_id)


async def test_project_prefix_and_sut_references(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Protect the prefix, reserve a deleted prefix and store versioned SUT references without secrets."""
    admin = await _headers(isolated_db, administrator)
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
        changed = await client.post(f'{url}/sut-targets', headers=admin, json=body)
        assert changed.status_code == 200 and changed.json()['version'] == 1
        assert_contract_error(await client.post(f'{url}/sut-targets', headers=admin, json=body), 409, 'STALE_REVISION')
        assert (await client.get(url, headers=admin)).json()['sutTargets'] == changed.json()
        same = await client.post(f'{url}/sut-targets', headers=admin, json=body | {'expectedVersion': 1})
        assert same.json() == changed.json()


async def test_catalog_scope_and_revisions(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Cross project boundaries with indistinguishable 404s and preserve historical step identities."""
    admin = await _headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email='builder@example.org', hashed_password='fixture', role='user')
    member = await _headers(isolated_db, member_id)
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
        assert_contract_error(
            await client.put(case_url, headers=member, json=case_body | {'expectedRevision': 1}),
            409,
            'STALE_REVISION',
        )
        assert (await client.put(access, headers=admin, json={'projectIds': []})).status_code == 204
        assert_contract_error(await client.get(case_url, headers=member), 404, 'NOT_FOUND')


async def test_role_changes_preserve_an_active_admin(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Refuse a demotion while no other active administrator can manage the instance."""
    admin = await _headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email='promote@example.org', hashed_password='fixture', role='user')
    member = await _headers(isolated_db, member_id)
    async with client_for_console() as client:
        own_role = f'{API}/users/{administrator}/role'
        assert_contract_error(
            await client.put(own_role, headers=admin, json={'role': 'user'}), 409, 'LAST_ADMIN_REQUIRED'
        )
        assert (
            await client.put(f'{API}/users/{member_id}/role', headers=admin, json={'role': 'admin'})
        ).status_code == 204
        assert (await client.get(f'{API}/me', headers=member)).json()['role'] == 'admin'
        assert (await client.put(own_role, headers=admin, json={'role': 'user'})).status_code == 204
        assert (await client.get(f'{API}/me', headers=admin)).json()['role'] == 'user'
