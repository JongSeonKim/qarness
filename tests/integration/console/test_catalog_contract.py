import re

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import select

from backend.app.catalog.model import ProjectDeletion, Tool
from backend.app.catalog.service import tools as stored_tools
from backend.app.console.schema import CreateUser
from backend.app.console.schema import catalog as payloads
from backend.app.console.service import projects, test_cases, tools, user_access, user_management
from backend.app.system.model import Audit
from backend.app.user.model import Account, AccountPermission, AccountProject, AccountRole, WebSession
from backend.app.user.security import session
from backend.app.user.service import add_human, sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.core import registrar
from backend.database.db import open_request_session
from tests.support.catalog_contract import CASES, schema_adapter
from tests.support.console_accounts import (
    API,
    ORIGIN_HEADER,
    assert_contract_error,
    client_for_console,
    issue_session_headers,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_REQUEST_CHECKS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures/contracts/sessions.yaml').read_text(encoding='utf-8')
)['request_checks']
_TARGET = {'name': 'shop', 'url': 'https://qa.example.org'}
_TOOL = {'name': 'Inspect', 'purpose': 'Inspect layout', 'requiresBrowserSession': True, 'bodyMarkdown': 'Open it.'}
_STEP = {'title': 'Open', 'bodyMarkdown': 'Open the page.'}
_CASE = {'name': 'Read homepage', 'outlineMarkdown': '', 'exclusiveRun': False, 'steps': [_STEP]}
_CURRENT_PC = {'deviceId': 'D1', 'generation': 1}
_SETTINGS = {'provider': 'codex', 'model': 'a', 'reasoningEffort': None}
_PERMISSIONS = {'console.qa.read', 'console.qa.write', 'console.project.manage', 'console.user.manage'}
_MANAGED = {'console.project.manage', 'console.user.manage'}


@dataclass(frozen=True)
class CatalogSetup:
    admin: dict[str, str]
    project_id: str
    member_id: UUID
    case_id: str
    tool_id: str
    category_id: str

    def request(
        self, operation: str, input_schema: str | None, *, target: UUID | None = None
    ) -> tuple[str, str, dict | None]:
        method, path = operation.split(' C', 1)
        item_id = (
            self.category_id
            if '/tc-categories' in path
            else self.case_id
            if '/test-cases' in path
            else self.tool_id
            if '/tools' in path
            else str(target or self.member_id)
        )
        body = {
            'CreateUser': {'email': 'new@example.org', 'projectIds': []},
            'CreateProject': {'name': 'New project', 'key': 'NEW'},
            'ProjectName': {'name': 'Renamed project'},
            'TargetListChange': {'expectedVersion': 0, 'targets': [_TARGET]},
            'ProjectAssignments': {'projectIds': [self.project_id]},
            'ChangeRole': {'role': 'admin'},
            'AddCases': {'tcIds': [self.case_id]},
            'ReplaceAssignees': {'assigneeIds': [str(self.member_id)], 'expectedAssigneeVersion': 1},
            'RoundCreate': {'sutVersion': 'v1', 'tcIds': [], 'defaultsRevision': 0},
            'ProposalDecision': {'decision': 'approve'},
            'Batch': {
                'expectedProfiles': {'tc': {'profileId': self.case_id, 'revision': 1}},
                'items': [{'tcId': self.case_id, 'itemKey': self.case_id, 'expectedAttemptNo': 0}],
            },
            'ChooseProfile': {'profileId': self.case_id},
            'CancelWaiting': {'expectedAttemptNo': 1},
            'InboxChange': {'read': True},
            'Reason': {'expectedAttemptNo': 1, 'reason': 'stop'},
            'ToolInput': _TOOL | {'name': 'Second tool'},
            'CategoryCreate': {'name': '결제'},
            'CategoryRename': {'name': '발주', 'expectedName': '주문'},
            'CategoryDelete': {'expectedName': '주문', 'expectedTcCount': 0},
            'ToolChange': _TOOL | {'expectedRevision': 1},
            'CaseInput': _CASE,
            'CaseChange': _CASE | {'expectedRevision': 1, 'steps': [_STEP | {'stepNo': 1}]},
            'Approval': {'expectedGeneration': 0},
            'UpdateProfile': _CURRENT_PC | {'expectedRevision': 0, 'value': _SETTINGS},
            'ArchiveProfile': _CURRENT_PC | {'expectedRevision': 1},
            'ProviderChange': _CURRENT_PC | {'expectedRevision': 0, 'enabled': False},
        }.get(input_schema)
        return method, API + path.format(projectId=self.project_id, id=item_id, role='tc', runId=item_id), body


async def _project(client: httpx.AsyncClient, headers: dict[str, str], key: str = 'QA') -> str:
    response = await client.post(f'{API}/projects', headers=headers, json={'name': key, 'key': key})
    assert response.status_code == 201
    return response.json()['id']


@pytest.fixture
async def setup(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> CatalogSetup:
    """Create persisted catalog entries so denied reads and writes would otherwise succeed."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email='catalog-member@example.org', hashed_password='fixture', role='user')
    async with client_for_console() as client:
        project_id = await _project(client, admin)
        project = f'{API}/projects/{project_id}'
        case = await client.post(f'{project}/test-cases', headers=admin, json=_CASE)
        tool = await client.post(f'{project}/tools', headers=admin, json=_TOOL)
        category = await client.post(f'{project}/tc-categories', headers=admin, json={'name': '주문'})
        assert case.status_code == tool.status_code == category.status_code == 201
    return CatalogSetup(admin, project_id, member_id, case.json()['id'], tool.json()['id'], category.json()['id'])


def _parameters(rows: list[list], label: int = 0) -> list:
    return [pytest.param(*row, id=str(row[label])) for row in rows]


@pytest.mark.parametrize(
    ('operation', 'permission', 'input_schema', 'status', 'output', '_conflicts'), _parameters(CASES['catalog_routes'])
)
async def test_catalog_route(
    setup: CatalogSetup,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    operation: str,
    permission: str,
    input_schema: str | None,
    status: int,
    output: str | None,
    _conflicts: list[str],
) -> None:
    """Every registered operation enforces its contract permission and emits its response shape."""
    method, url, body = setup.request(operation, input_schema)
    async with client_for_console() as client:
        async with isolated_db.begin() as db:
            denied = AccountPermission(account_id=administrator, code=permission, effect='deny')
            db.add(denied)
        assert_contract_error(await client.request(method, url, headers=setup.admin, json=body), 403, 'FORBIDDEN')
        async with isolated_db.begin() as db:
            await db.delete(await db.get_one(AccountPermission, (administrator, permission)))
        response = await client.request(method, url, headers=setup.admin, json=body)
        assert response.status_code == status
        if output:
            schema_adapter(output).validate_json(response.content)
        else:
            assert not response.content


_MANAGEMENT_CASES = [
    pytest.param(row[0], row[1], row[2], id=row[0]) for row in CASES['catalog_routes'] if row[1] in _MANAGED
]
_WRITE_CASES = [
    pytest.param(row[0], row[2], id=row[0]) for row in CASES['catalog_routes'] if row[0].startswith(('POST ', 'PUT '))
]


@pytest.mark.parametrize(('operation', 'permission', 'input_schema'), _MANAGEMENT_CASES)
@pytest.mark.parametrize('grant', ['inherited', 'explicit'])
async def test_catalog_member_cannot_manage(
    setup: CatalogSetup,
    isolated_db: async_sessionmaker[AsyncSession],
    operation: str,
    permission: str,
    input_schema: str | None,
    grant: str,
) -> None:
    """A regular member cannot change access or promote their own account, even with an individual grant."""
    if grant == 'explicit':
        async with isolated_db.begin() as db:
            db.add(AccountPermission(account_id=setup.member_id, code=permission, effect='allow'))
    headers = await issue_session_headers(isolated_db, setup.member_id)
    method, url, body = setup.request(operation, input_schema, target=setup.member_id)
    async with client_for_console() as client:
        assert_contract_error(await client.request(method, url, headers=headers, json=body), 403, 'FORBIDDEN')


@pytest.mark.parametrize(('operation', 'input_schema'), _WRITE_CASES)
@pytest.mark.parametrize('header', ['missing', 'wrong'])
async def test_catalog_write_requires_account_header(
    setup: CatalogSetup, operation: str, input_schema: str, header: str
) -> None:
    """Reject writes with a missing or different account header, even for a valid administrator."""
    method, url, body = setup.request(operation, input_schema)
    headers = dict(setup.admin)
    headers.pop('X-QA-User')
    if header == 'wrong':
        headers['X-QA-User'] = str(setup.member_id)
    async with client_for_console() as client:
        assert_contract_error(await client.request(method, url, headers=headers, json=body), 403, 'FORBIDDEN')


@pytest.mark.parametrize(('operation', 'input_schema'), _WRITE_CASES)
@pytest.mark.parametrize('origin', [None, 'https://other.example.org'], ids=['missing', 'mismatched'])
async def test_catalog_write_requires_origin(
    setup: CatalogSetup, operation: str, input_schema: str, origin: str | None
) -> None:
    """Reject foreign or missing origins on each otherwise authorized catalog write."""
    method, url, body = setup.request(operation, input_schema)
    headers = dict(setup.admin)
    if origin is None:
        headers.pop('Origin')
    else:
        headers['Origin'] = origin
    async with client_for_console() as client:
        assert_contract_error(await client.request(method, url, headers=headers, json=body), 403, 'ORIGIN_MISMATCH')


@pytest.mark.parametrize(
    ('role', 'allowed', 'assigned', 'count', 'managed_status', 'detail_status', 'show_managed'),
    CASES['project_access'],
)
async def test_project_access(
    setup: CatalogSetup,
    isolated_db: async_sessionmaker[AsyncSession],
    role: str,
    allowed: list[str],
    *,
    assigned: bool,
    count: int | None,
    managed_status: int,
    detail_status: int,
    show_managed: bool,
) -> None:
    """Check existence hiding and sensitive SUT/member fields with populated management data."""
    project_id = UUID(setup.project_id)
    async with isolated_db.begin() as db:
        actor = await add_human(db, email='actor@example.org', hashed_password='fixture', role=role)
        db.add(AccountProject(account_id=setup.member_id, project_id=project_id))
        if assigned:
            db.add(AccountProject(account_id=actor, project_id=project_id))
        for permission in _PERMISSIONS:
            db.add(
                AccountPermission(
                    account_id=actor, code=permission, effect='allow' if permission in allowed else 'deny'
                )
            )
    actor_headers = await issue_session_headers(isolated_db, actor)
    async with client_for_console() as client:
        url = f'{API}/projects/{project_id}'
        sut = await client.post(
            f'{url}/sut-targets', headers=setup.admin, json={'expectedVersion': 0, 'targets': [_TARGET]}
        )
        assert sut.status_code == 200
        projects = await client.get(f'{API}/projects', headers=actor_headers)
        if count is None:
            assert_contract_error(projects, 403, 'FORBIDDEN')
        else:
            assert len(projects.json()) == count
        managed = await client.get(f'{API}/admin/projects', headers=actor_headers)
        assert managed.status_code == managed_status
        detail = await client.get(url, headers=actor_headers)
        assert detail.status_code == detail_status
        if detail_status == 404:
            assert_contract_error(detail, 404, 'NOT_FOUND')
            assert_contract_error(await client.get(f'{url}/tools', headers=actor_headers), 404, 'NOT_FOUND')
        elif detail_status == 200:
            body = detail.json()
            if show_managed:
                assert body['sutTargets'] == sut.json()
                assert body['defaultSutUrls'] == {_TARGET['name']: _TARGET['url']}
                assert [row['id'] for row in body['accounts']] == [str(setup.member_id)]
            else:
                assert body['sutTargets'] is None
                assert body['defaultSutUrls'] is None
                assert body['accounts'] == []


async def _category_rejection(
    client: httpx.AsyncClient, setup: CatalogSetup, method: str, url: str, condition: str
) -> tuple[str, dict]:
    """Arrange one rejected category write or TC selection and return its request."""
    root = f'{API}/projects/{setup.project_id}'
    categories = f'{root}/tc-categories'
    if condition == 'foreign_category':
        other = await _project(client, setup.admin, 'OTHER')
        foreign = await client.post(f'{API}/projects/{other}/tc-categories', headers=setup.admin, json={'name': '외부'})
        selected = foreign.json()['id']
    elif condition == 'deleted_category':
        selected = setup.category_id
        deletion = {'expectedName': '주문', 'expectedTcCount': 0}
        assert (await client.post(f'{categories}/{selected}/delete', headers=setup.admin, json=deletion)).is_success
    if condition == 'duplicate_name_key':
        second = await client.post(categories, headers=setup.admin, json={'name': '결 제'})
        assert second.status_code == 201
        rename = {'name': '결제', 'expectedName': '주문'}
        return url, rename if method == 'PUT' else {'name': '결제'}
    if condition == 'already_deleted':
        deletion = {'expectedName': '주문', 'expectedTcCount': 0}
        assert (await client.post(url, headers=setup.admin, json=deletion)).is_success
        return url, deletion
    if condition == 'changed_count':
        return url, {'expectedName': '주문', 'expectedTcCount': 1}
    if '/tc-categories/' in url:
        return f'{categories}/{selected}', {'name': '발주', 'expectedName': '외부'}
    body: dict[str, object] = _CASE | {'categoryIds': [selected]}
    if method == 'PUT':
        body |= {'expectedRevision': 1, 'steps': [_STEP | {'stepNo': 1}]}
    return url, body


@pytest.mark.parametrize(('operation', 'condition', 'status', 'code'), CASES['catalog_rejections'])
async def test_catalog_rejections(
    setup: CatalogSetup,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    operation: str,
    condition: str,
    status: int,
    code: str,
) -> None:
    """Translate project, account and catalog conflicts to their public errors."""
    async with client_for_console() as client:
        target = None
        if condition == 'non_human':
            target = uuid4()
            async with isolated_db.begin() as db:
                db.add(Account(id=target, kind='author', owner_id=administrator))
        if condition == 'deleted_key':
            from datetime import UTC, datetime

            async with isolated_db.begin() as db:
                db.add(
                    ProjectDeletion(
                        project_id=uuid4(),
                        project_key='DELETED',
                        name='Deleted',
                        deleted_user_id=administrator,
                        deleted_time=datetime.now(UTC),
                        counts={},
                        evidence_bytes=0,
                    )
                )
        method, url, _ = setup.request(operation, None, target=target)
        if 'category' in condition or condition in ('duplicate_name_key', 'already_deleted', 'changed_count'):
            url, body = await _category_rejection(client, setup, method, url, condition)
        elif condition == 'foreign_tool':
            foreign = await _project(client, setup.admin, 'OTHER')
            created = await client.post(f'{API}/projects/{foreign}/tools', headers=setup.admin, json=_TOOL)
            assert created.status_code == 201
            body = _CASE | {'toolIds': [created.json()['id']]}
            if method == 'PUT':
                body = {**body, 'expectedRevision': 1}
        elif condition == 'duplicate_tool_name':
            body = dict(_TOOL)
            if method == 'PUT':
                duplicate = await client.post(
                    url.rsplit('/', 1)[0], headers=setup.admin, json=_TOOL | {'name': 'Another'}
                )
                assert duplicate.status_code == 201
                url = f'{url.rsplit("/", 1)[0]}/{duplicate.json()["id"]}'
                body = {**body, 'expectedRevision': 1}
        else:
            body = {
                'active_key': {'name': 'New', 'key': 'QA'},
                'deleted_key': {'name': 'New', 'key': 'DELETED'},
                'same_name_different_urls': {
                    'expectedVersion': 0,
                    'targets': [_TARGET, _TARGET | {'url': 'https://example.org'}],
                },
                'missing_project': {'projectIds': [str(uuid4())]},
                'non_human': {'role': 'admin'},
            }[condition]
        assert_contract_error(await client.request(method, url, headers=setup.admin, json=body), status, code)


@pytest.mark.parametrize('method', ['POST', 'PUT'])
async def test_blank_tool_usage_write_is_rejected(
    setup: CatalogSetup,
    isolated_db: async_sessionmaker[AsyncSession],
    method: str,
) -> None:
    """Reject an empty Tool usage on create or update without changing the catalog."""
    url = f'{API}/projects/{setup.project_id}/tools'
    body = _TOOL | {'bodyMarkdown': ''}
    if method == 'POST':
        body = body | {'name': 'Second tool'}
    else:
        url = f'{url}/{setup.tool_id}'
        body = body | {'expectedRevision': 1}
    async with client_for_console() as client:
        response = await client.request(method, url, headers=setup.admin, json=body)
    assert_contract_error(response, 422, 'INVALID_PAYLOAD')
    async with isolated_db() as db:
        tools = (await db.scalars(select(Tool).where(Tool.project_id == UUID(setup.project_id)))).all()
        assert [(tool.id, tool.head_revision) for tool in tools] == [(UUID(setup.tool_id), 1)]


async def test_blank_tool_usage_reads_and_updates(
    setup: CatalogSetup,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Read stored blank usage, reject another blank update and save the next revision when filled."""
    async with isolated_db.begin() as db:
        blank = await stored_tools.create_tool(
            db,
            UUID(setup.project_id),
            stored_tools.ToolContent('Blank usage', 'Existing tool', False, ''),
            actor_id=administrator,
        )
    collection = f'{API}/projects/{setup.project_id}/tools'
    tool = {
        'name': 'Blank usage',
        'purpose': 'Existing tool',
        'requiresBrowserSession': False,
    }
    async with client_for_console() as client:
        listing = await client.get(collection, headers=setup.admin)
        assert listing.status_code == 200
        entry = next(item for item in listing.json() if item['id'] == str(blank.id))
        assert not entry['bodyMarkdown']
        detail = await client.get(f'{collection}/{blank.id}', headers=setup.admin)
        assert detail.status_code == 200 and not detail.json()['bodyMarkdown']
        rejected = await client.put(
            f'{collection}/{blank.id}',
            headers=setup.admin,
            json=tool | {'bodyMarkdown': '', 'expectedRevision': 1},
        )
        assert_contract_error(rejected, 422, 'INVALID_PAYLOAD')
        updated = await client.put(
            f'{collection}/{blank.id}',
            headers=setup.admin,
            json=tool | {'bodyMarkdown': 'Open it.', 'expectedRevision': 1},
        )
        assert updated.status_code == 200
        assert (updated.json()['revision'], updated.json()['bodyMarkdown']) == (2, 'Open it.')


@pytest.mark.parametrize(('kind', 'current', 'expected', 'change', 'status', 'version'), CASES['catalog_versions'])
async def test_catalog_versions(
    setup: CatalogSetup, kind: str, current: int, expected: int, *, change: bool, status: int, version: int
) -> None:
    """Increment the version only on change and retain the stored version after a stale write."""
    root = f'{API}/projects/{setup.project_id}/{kind}'
    operation = 'POST' if kind == 'sut-targets' else 'PUT'
    key = 'expectedVersion' if kind == 'sut-targets' else 'expectedRevision'
    field = 'version' if kind == 'sut-targets' else 'revision'
    item_id = setup.case_id if kind == 'test-cases' else setup.tool_id
    url = root if kind == 'sut-targets' else f'{root}/{item_id}'
    stored = {
        'sut-targets': {'targets': [_TARGET] if current else []},
        'test-cases': _CASE | {'steps': [_STEP | {'stepNo': 1}]},
        'tools': _TOOL,
    }[kind]
    initial = 0 if kind == 'sut-targets' else 1
    async with client_for_console() as client:
        if current > initial:
            if kind != 'sut-targets':
                stored = stored | {'name': 'Updated'}
            advanced = await client.request(operation, url, headers=setup.admin, json=stored | {key: initial})
            assert (advanced.status_code, advanced.json()[field]) == (200, current)
        if change and kind == 'sut-targets':
            body = {'targets': [_TARGET]}
        else:
            body = stored | ({'name': 'Changed'} if change else {})
        result = await client.request(operation, url, headers=setup.admin, json=body | {key: expected})
        if status == 409:
            assert_contract_error(result, status, 'STALE_REVISION')
            read = await client.get(
                url.removesuffix('/sut-targets') if kind == 'sut-targets' else url, headers=setup.admin
            )
            result_body = read.json()['sutTargets'] if kind == 'sut-targets' else read.json()
        else:
            assert result.status_code == status
            result_body = result.json()
        assert result_body[field] == version


@pytest.mark.parametrize(('existing', 'last', 'supplied', 'status', 'saved'), CASES['catalog_steps'])
async def test_catalog_step_numbers(
    setup: CatalogSetup, existing: list[int], last: int, supplied: list[int | None], status: int, saved: list[int]
) -> None:
    """Keep current step numbers on reorder and refuse deleted or unissued numbers."""
    url = f'{API}/projects/{setup.project_id}/test-cases/{setup.case_id}'
    async with client_for_console() as client:
        steps = [_STEP | {'stepNo': 1}, *(_STEP for _ in range(last - 1))]
        for revision, body in enumerate((steps, [_STEP | {'stepNo': number} for number in existing]), 1):
            result = await client.put(
                url, headers=setup.admin, json=_CASE | {'expectedRevision': revision, 'steps': body}
            )
            assert result.status_code == 200
        result = await client.put(
            url,
            headers=setup.admin,
            json=_CASE | {'expectedRevision': 3, 'steps': [_STEP | {'stepNo': number} for number in supplied]},
        )
        if status == 422:
            assert_contract_error(result, status, 'INVALID_PAYLOAD')
        else:
            assert result.status_code == status
        persisted = await client.get(url, headers=setup.admin)
        assert [step['stepNo'] for step in persisted.json()['steps']] == saved


_ROLE_TARGET_REGRESSIONS = (
    pytest.param(2, 'active', 'admin', 'user', 204, None, 1, 'other', id='demote-other-active-admin'),
)


@pytest.mark.parametrize(
    ('count', 'state', 'old', 'new', 'status', 'code', 'audits', 'target_kind'),
    [*((*row, 'self') for row in CASES['catalog_roles']), *_ROLE_TARGET_REGRESSIONS],
)
async def test_catalog_roles(
    setup: CatalogSetup,
    isolated_db: async_sessionmaker[AsyncSession],
    administrator: UUID,
    count: int,
    state: str,
    old: str,
    new: str,
    status: int,
    code: str | None,
    audits: int,
    target_kind: str,
) -> None:
    """Apply role changes under the last-admin rule and audit each actual change."""
    from sqlalchemy import func, select

    from backend.app.system.model import Audit

    target = setup.member_id
    async with isolated_db.begin() as db:
        if old == 'admin' and state == 'active':
            target = administrator
            if count == 2:
                other_admin = await add_human(
                    db, email='second-admin@example.org', hashed_password='fixture', role='admin'
                )
                if target_kind == 'other':
                    target = other_admin
        elif old == 'admin':
            target = await add_human(db, email='admin-target@example.org', hashed_password='fixture', role='admin')
            (await db.get_one(Account, target)).status = state

    target_headers = setup.admin
    if target != administrator and state == 'active':
        target_headers = await issue_session_headers(isolated_db, target)

    async with client_for_console() as client:
        result = await client.put(f'{API}/users/{target}/role', json={'role': new}, headers=setup.admin)
        if code:
            assert_contract_error(result, status, code)
        else:
            assert result.status_code == status
        if state == 'active':
            identity = await client.get(f'{API}/me', headers=target_headers)
            assert identity.status_code == 200
            assert identity.json()['role'] == (old if code else new)
    async with isolated_db() as db:
        assert await db.scalar(select(func.count()).select_from(Audit).where(Audit.event == 'role_changed')) == audits


@pytest.mark.parametrize(
    ('operation', 'change', 'permission', 'status', 'code'),
    [
        ('create_project', 'deny', 'console.project.manage', 403, 'FORBIDDEN'),
        ('rename_project', 'demote', None, 403, 'FORBIDDEN'),
        ('replace_sut_targets', 'deny', 'console.project.manage', 403, 'FORBIDDEN'),
        ('write_user_role', 'revoke', None, 401, 'SESSION_EXPIRED'),
        ('write_user_role', 'deny', 'console.user.manage', 403, 'FORBIDDEN'),
        ('write_user_role', 'demote', None, 403, 'FORBIDDEN'),
        ('write_user_access', 'deny', 'console.user.manage', 403, 'FORBIDDEN'),
        ('create_user', 'demote', None, 403, 'FORBIDDEN'),
        ('edit_test_case', 'unassign', None, 404, 'NOT_FOUND'),
        ('edit_test_case', 'deny', 'console.qa.write', 403, 'FORBIDDEN'),
        ('edit_tool', 'unassign', None, 404, 'NOT_FOUND'),
        ('edit_tool', 'restrict', None, 403, 'PASSWORD_CHANGE_REQUIRED'),
    ],
)
async def test_write_use_cases_recheck_after_authentication(
    setup: CatalogSetup,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    operation: str,
    change: str,
    permission: str | None,
    status: int,
    code: str,
) -> None:
    """Call the use case directly after changing a previously authenticated actor's access."""
    project_id = UUID(setup.project_id)
    actor_id = setup.member_id if change == 'unassign' else administrator
    async with isolated_db.begin() as db:
        if change == 'unassign':
            db.add(AccountProject(account_id=actor_id, project_id=project_id))
        account = await db.get_one(Account, actor_id)
        token = sessions.issue_session(db, account, now=sessions.now_utc()).token

    async with isolated_db.begin() as db:
        actor = await sessions.authenticate(db, token)
        identity = actor.identity
        if change == 'deny':
            db.add(AccountPermission(account_id=actor_id, code=permission, effect='deny'))
        elif change == 'demote':
            await db.delete(await db.get_one(AccountRole, (actor_id, 'admin')))
            db.add(AccountRole(account_id=actor_id, role='user'))
        elif change == 'revoke':
            await sessions.revoke_session(db, identity.session_id, now=sessions.now_utc())
        elif change == 'unassign':
            assert project_id in (await sessions.project_scope(db, actor) or [])
            await db.delete(await db.get_one(AccountProject, (actor_id, project_id)))
        elif change == 'restrict':
            # Keep the authenticated session ID while moving its persisted scope.
            account = await db.get_one(Account, actor_id)
            account.must_change_password = True
            account.temporary_password_expires_at = sessions.now_utc() + timedelta(hours=1)
            session = await db.get_one(WebSession, identity.session_id)
            session.scope = 'password_change'

    request_id = uuid4()
    calls = {
        'create_project': lambda: projects.create_project(
            identity, isolated_db, payloads.CreateProject(name='Another', key='NEW'), request_id
        ),
        'rename_project': lambda: projects.rename_project(
            identity, isolated_db, project_id, payloads.ProjectName(name='Renamed'), request_id
        ),
        'replace_sut_targets': lambda: projects.replace_sut_targets(
            identity,
            isolated_db,
            project_id,
            payloads.TargetListChange.model_validate({'expectedVersion': 0, 'targets': [_TARGET]}),
            AsyncMock(side_effect=AssertionError('Unexpected secret resolution')),
            request_id,
        ),
        'write_user_role': lambda: user_access.write_user_role(
            identity, isolated_db, setup.member_id, payloads.ChangeRole(role='admin'), request_id
        ),
        'write_user_access': lambda: user_access.write_user_access(
            identity,
            isolated_db,
            setup.member_id,
            payloads.ProjectAssignments.model_validate({'projectIds': [project_id]}),
            request_id,
        ),
        'create_user': lambda: user_management.create_user(
            identity, CreateUser.model_validate({'email': 'new@example.org', 'projectIds': []}), isolated_db, request_id
        ),
        'edit_test_case': lambda: test_cases.edit_test_case(
            identity,
            isolated_db,
            project_id,
            UUID(setup.case_id),
            payloads.CaseChange.model_validate(_CASE | {'name': 'Edited', 'expectedRevision': 1}),
        ),
        'edit_tool': lambda: tools.edit_tool(
            identity,
            isolated_db,
            project_id,
            UUID(setup.tool_id),
            payloads.ToolChange.model_validate(_TOOL | {'purpose': 'Edited', 'expectedRevision': 1}),
        ),
    }
    with pytest.raises(ContractFailureError) as error:
        await calls[operation]()
    assert (error.value.status, error.value.code) == (status, code)
    if operation == 'create_user':
        async with isolated_db() as db:
            rejected = await db.scalar(select(Audit).where(Audit.request_id == request_id))
        assert rejected is not None
        assert (rejected.event, rejected.source, rejected.outcome, rejected.reason_code) == (
            'user_created',
            's13',
            'rejected',
            'FORBIDDEN',
        )
        assert (rejected.actor_id, rejected.details) == (administrator, {'actorRole': 'user'})


async def test_write_dependency_checks_permission_before_use_case(
    setup: CatalogSetup,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject a denied project write even when the use case performs no permission check."""
    async with isolated_db.begin() as db:
        db.add(AccountPermission(account_id=administrator, code='console.project.manage', effect='deny'))
    use_case = AsyncMock(side_effect=AssertionError('The dependency must stop this request'))
    monkeypatch.setattr(projects, 'create_project', use_case)
    async with client_for_console() as client:
        result = await client.post(f'{API}/projects', headers=setup.admin, json={'key': 'NEW', 'name': 'Another'})
    assert_contract_error(result, 403, 'FORBIDDEN')
    use_case.assert_not_awaited()


@pytest.mark.parametrize('resource', ['test-cases', 'tools'])
async def test_admin_catalog_list_rejects_missing_project(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], resource: str
) -> None:
    """Reject a missing project for an administrator with access to all existing projects."""
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.get(f'{API}/projects/{uuid4()}/{resource}', headers=headers)
    assert_contract_error(response, 404, 'NOT_FOUND')


_QA = ('console.qa.read', 'console.qa.write')
# Every console write with a path ID and the permissions its contract names. Personal writes need none.
_UUID_WRITE_PATHS = [
    (row[0], row[2], (row[1],))
    for row in CASES['catalog_routes']
    if row[0].startswith(('POST ', 'PUT ')) and '{' in row[0]
] + [
    ('POST C/users/{id}/temporary-password', None, ('console.user.manage',)),
    ('POST C/users/{id}/disable', None, ('console.user.manage',)),
    ('POST C/users/{id}/reactivate', None, ('console.user.manage',)),
    ('PATCH C/projects/{projectId}/inbox/{id}', 'InboxChange', ('console.qa.read',)),
    ('POST C/proposals/{id}/decision', 'ProposalDecision', ('console.qa.write',)),
    ('POST C/projects/{projectId}/rounds', 'RoundCreate', _QA),
    ('POST C/rounds/{id}/cases', 'AddCases', _QA),
    ('PUT C/rounds/{id}/assignees', 'ReplaceAssignees', _QA),
    ('POST C/rounds/{id}/runs', 'Batch', _QA),
    ('PUT C/rounds/{id}/my-profiles/{role}', 'ChooseProfile', _QA),
    ('POST C/runs/{runId}/cancel', 'CancelWaiting', _QA),
    ('POST C/runs/{runId}/stop', 'Reason', _QA),
    ('POST C/runs/{runId}/cleanup', 'Reason', _QA),
    ('PUT C/me/daemon/profiles/{id}', 'UpdateProfile', ()),
    ('POST C/me/daemon/profiles/{id}/archive', 'ArchiveProfile', ()),
]
_OPAQUE_WRITE_PATHS = [
    ('POST C/daemon/pairings/{id}/approve', 'Approval', ()),
    ('POST C/daemon/pairings/{id}/cancel', None, ()),
    ('PUT C/me/daemon/providers/{id}', 'ProviderChange', ()),
]
_WRITE_PATHS = [*_UUID_WRITE_PATHS, *_OPAQUE_WRITE_PATHS]
# Writes without a path ID have no path format to check, only a permission.
_CREATE_PATHS = [
    ('POST C/projects', 'CreateProject', ('console.project.manage',)),
    ('POST C/users', 'CreateUser', ('console.user.manage',)),
]


def test_write_path_validation_vectors_cover_registered_routes() -> None:
    """Require an HTTP precedence vector for every console write with path parameters."""
    app = registrar.register_app()
    paths = {
        (method.upper(), re.sub(r'{[^}]+}', '{}', path))
        for path, methods in app.openapi()['paths'].items()
        if path.startswith(API + '/') and '{' in path
        for method in methods
        if method in {'post', 'put', 'patch', 'delete'}
    }
    vectors = {
        (method, re.sub(r'{[^}]+}', '{}', API + path))
        for operation, *_ in _WRITE_PATHS
        for method, path in [operation.split(' C', 1)]
    }
    assert vectors == paths


@pytest.mark.parametrize(('operation', 'input_schema'), [row[:2] for row in _UUID_WRITE_PATHS])
async def test_write_checks_the_session_before_the_path_format(
    setup: CatalogSetup, operation: str, input_schema: str | None
) -> None:
    """An invalid value in any typed path slot returns 401 without a session and 422 with one."""
    method, url, body = setup.request(operation, input_schema)
    if input_schema is None:
        body = {'expectedVersion': 1}
    parts = url.split('/')
    ids = {setup.project_id, setup.tool_id, setup.case_id, setup.category_id, str(setup.member_id), 'tc'}
    path_slots = [index for index, part in enumerate(parts) if part in ids]
    assert len(path_slots) == len(re.findall(r'{[^}]+}', operation))
    signed_in = setup.admin | {'Idempotency-Key': 'validate-path'}
    async with client_for_console() as client:
        for index in path_slots:
            malformed = '/'.join([*parts[:index], 'not-a-uuid', *parts[index + 1 :]])
            refused = await client.request(method, malformed, headers=ORIGIN_HEADER, json=body)
            assert_contract_error(refused, 401, 'SESSION_EXPIRED')
            invalid = await client.request(method, malformed, headers=signed_in, json=body)
            assert_contract_error(invalid, 422, 'INVALID_PAYLOAD')


@pytest.mark.parametrize(
    ('operation', 'input_schema', 'permission'),
    [(operation, schema, code) for operation, schema, codes in [*_WRITE_PATHS, *_CREATE_PATHS] for code in codes],
)
async def test_write_declares_and_rechecks_its_permission(
    setup: CatalogSetup,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    input_schema: str | None,
    permission: str,
) -> None:
    """Losing the permission stops a write both before its body is read and after the route has let it in.

    An administrator write also stops a regular user who was granted the permission, before the body is read.
    """

    @asynccontextmanager
    async def revoke_once_authorized(factory: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession]:
        async with open_request_session(factory) as db:
            yield db
        async with isolated_db.begin() as db:
            db.add(AccountPermission(account_id=administrator, code=permission, effect='deny'))

    method, url, body = setup.request(operation, input_schema)
    headers = setup.admin | {'Idempotency-Key': 'permission'}
    async with client_for_console() as client:
        with monkeypatch.context() as patch:
            patch.setattr(session, 'open_request_session', revoke_once_authorized)
            late = await client.request(method, url, headers=headers, json=body or {'expectedVersion': 1})
        assert_contract_error(late, 403, 'FORBIDDEN')
        async with isolated_db() as db:
            assert await db.get(AccountPermission, (administrator, permission)), 'The route has to let the write in'
        assert_contract_error(await client.request(method, url, headers=headers, json={}), 403, 'FORBIDDEN')
        if permission in _MANAGED:
            async with isolated_db.begin() as db:
                db.add(AccountPermission(account_id=setup.member_id, code=permission, effect='allow'))
            member = await issue_session_headers(isolated_db, setup.member_id)
            refused = await client.request(method, url, headers=member | {'Idempotency-Key': 'member'}, json={})
            assert_contract_error(refused, 403, 'FORBIDDEN')


# A write and a read of each way to authorize: in a session of its own or in the snapshot the route answers from.
_CHECKED_ROUTES = {
    'write': [
        ('PUT C/projects/{projectId}/test-cases/{id}', 'CaseChange', 'console.qa.write'),
        ('POST C/projects/{projectId}/rounds', 'RoundCreate', 'console.qa.write'),
    ],
    'read': [
        ('GET C/projects/{projectId}/test-cases/{id}', None, 'console.qa.read'),
        ('GET C/runs/{projectId}/evidence/{id}', None, 'console.qa.read'),
    ],
}


@pytest.mark.parametrize(
    ('operation', 'input_schema', 'permission', 'failing', 'status', 'code'),
    [
        pytest.param(*route, failing, status, code, id=f'{route[0]}-{"+".join(failing)}')
        for kind, failing, status, code in _REQUEST_CHECKS
        for route in _CHECKED_ROUTES[kind]
    ],
)
async def test_request_checks_answer_with_the_first_failure(
    setup: CatalogSetup,
    isolated_db: async_sessionmaker[AsyncSession],
    operation: str,
    input_schema: str | None,
    permission: str,
    failing: list[str],
    status: int,
    code: str,
) -> None:
    """A request that fails several checks at once is answered by the first of them in the contract's order."""
    async with isolated_db.begin() as db:
        until = datetime.now(UTC) + timedelta(hours=1) if 'restricted' in failing else None
        actor = await add_human(
            db, email='checked@example.org', hashed_password='fixture', role='admin', temporary_until=until
        )
        if 'permission' in failing:
            db.add(AccountPermission(account_id=actor, code=permission, effect='deny'))
    headers = await issue_session_headers(isolated_db, actor) | {'Idempotency-Key': 'request-checks'}
    if 'origin' in failing:
        headers['Origin'] = 'https://other.example.org'
    if 'session' in failing:
        del headers['Cookie']
    if 'tab_user' in failing:
        headers['X-QA-User'] = str(setup.member_id)
    method, url, body = setup.request(operation, input_schema)
    if 'target' in failing:
        url = url.replace(setup.project_id, str(uuid4()))
    if 'format' in failing and method == 'GET':
        url = f'{url.rpartition("/")[0]}/not-a-uuid'
    elif 'format' in failing:
        body = {}
        headers['Idempotency-Key'] = ' '
    async with client_for_console() as client:
        response = await client.request(method, url, headers=headers, json=body)
    assert_contract_error(response, status, code)


@pytest.mark.parametrize(('operation', 'input_schema'), [row[:2] for row in _OPAQUE_WRITE_PATHS])
async def test_write_to_an_opaque_path_requires_a_session(
    setup: CatalogSetup, operation: str, input_schema: str | None
) -> None:
    """Pairing request IDs and provider names have no format to check; without a session they are still refused."""
    method, url, body = setup.request(operation, input_schema)
    async with client_for_console() as client:
        refused = await client.request(method, url, headers=ORIGIN_HEADER, json=body)
    assert_contract_error(refused, 401, 'SESSION_EXPIRED')
