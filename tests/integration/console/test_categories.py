from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.model import TcCategory
from backend.app.catalog.model import TestCase as CaseHead
from backend.app.catalog.model import TestCaseCategory as CaseCategory
from backend.app.catalog.model import TestCaseRevision as CaseRevision
from backend.app.system.crud import audit as audit_crud
from backend.app.system.model import Audit
from backend.app.user.service import add_human
from tests.support.catalog_contract import CASES
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers
from tests.support.project_locks import ordered_behind_project_lock

if TYPE_CHECKING:
    from collections.abc import Coroutine

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

# The category IDs of the contract vectors, mapped to the IDs the server issues.
_VECTOR_A, _VECTOR_B, _VECTOR_C = (f'71000000-0000-4000-8000-00000000000{number}' for number in (1, 2, 3))
_NAMES = {_VECTOR_A: '주문', _VECTOR_B: '결제', _VECTOR_C: '배송'}


def _case(name: str = '확인', **fields: object) -> dict[str, object]:
    return {
        'name': name,
        'outlineMarkdown': '',
        'exclusiveRun': False,
        'steps': [{'title': '열기', 'bodyMarkdown': '연다.'}],
        **fields,
    }


class Project:
    """One project with the contract's three categories, managed by an administrator."""

    def __init__(self, client: httpx.AsyncClient, admin: dict[str, str], project_id: str) -> None:
        self.client = client
        self.admin = admin
        self.id = project_id
        self.root = f'{API}/projects/{project_id}'
        self.ids: dict[str, str] = {}

    @classmethod
    async def create(cls, client: httpx.AsyncClient, admin: dict[str, str], key: str = 'QA') -> Project:
        created = await client.post(f'{API}/projects', headers=admin, json={'key': key, 'name': key})
        project = cls(client, admin, created.json()['id'])
        for vector, name in _NAMES.items():
            category = await client.post(f'{project.root}/tc-categories', headers=admin, json={'name': name})
            assert category.status_code == 201
            project.ids[vector] = category.json()['id']
        return project

    def selected(self, vectors: list[str]) -> list[str]:
        return sorted(self.ids[vector] for vector in vectors)

    async def case(self, *vectors: str, fields: dict[str, object] | None = None) -> dict:
        body = _case() | {'categoryIds': self.selected(list(vectors))} | (fields or {})
        response = await self.client.post(
            f'{self.root}/test-cases', headers=self.admin | {'Idempotency-Key': str(uuid4())}, json=body
        )
        assert response.status_code == 201
        return response.json()

    async def save(self, case: dict, *, headers: dict[str, str] | None = None, **fields: object) -> httpx.Response:
        body = _case(case['name'], steps=case['steps'], expectedRevision=case['revision'], **fields)
        return await self.client.put(f'{self.root}/test-cases/{case["id"]}', headers=headers or self.admin, json=body)

    async def read(self, case: dict, revision: int | None = None) -> dict:
        suffix = '' if revision is None else f'?rev={revision}'
        return (await self.client.get(f'{self.root}/test-cases/{case["id"]}{suffix}', headers=self.admin)).json()

    async def categories(self) -> dict[str, tuple[str, int]]:
        rows = (await self.client.get(f'{self.root}/tc-categories', headers=self.admin)).json()
        return {row['id']: (row['name'], row['tcCount']) for row in rows}

    async def rename(self, vector: str, name: str, expected: str) -> httpx.Response:
        url = f'{self.root}/tc-categories/{self.ids[vector]}'
        return await self.client.put(url, headers=self.admin, json={'name': name, 'expectedName': expected})

    async def delete(
        self, vector: str, name: str, count: int, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        url = f'{self.root}/tc-categories/{self.ids[vector]}/delete'
        body = {'expectedName': name, 'expectedTcCount': count}
        return await self.client.post(url, headers=headers or self.admin, json=body)


async def _revision_count(isolated_db: async_sessionmaker[AsyncSession]) -> int:
    async with isolated_db() as db:
        return (await db.execute(select(func.count()).select_from(CaseRevision))).scalar_one()


async def _category_events(isolated_db: async_sessionmaker[AsyncSession]) -> list[tuple[str, dict]]:
    async with isolated_db() as db:
        rows = await db.execute(
            select(Audit.event, Audit.details).where(Audit.subject_type == 'tc_category').order_by(Audit.at)
        )
        return [(event, details) for event, details in rows]


async def test_category_names_projects_and_management_rights(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Keep names unique per project and leave management to an administrator with the permission."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        member_id = await add_human(db, email='member@example.org', hashed_password='fixture', role='user')
    member = await issue_session_headers(isolated_db, member_id)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        other = await Project.create(client, admin, 'QB')
        url = f'{project.root}/tc-categories'
        item = f'{url}/{project.ids[_VECTOR_A]}'
        assert_contract_error(await client.get(url, headers=member), 404, 'NOT_FOUND')
        await client.put(
            f'{API}/users/{member_id}/projects',
            headers=admin,
            json={'expectedProjectIds': [], 'projectIds': [project.id]},
        )

        assert len((await client.get(url, headers=member)).json()) == 3
        assert_contract_error(await client.get(f'{other.root}/tc-categories', headers=member), 404, 'NOT_FOUND')
        rename = {'name': '새 이름', 'expectedName': '주문'}
        delete = {'expectedName': '주문', 'expectedTcCount': 0}
        for denied in (
            await client.post(url, headers=member, json={'name': '새 이름'}),
            await client.put(item, headers=member, json=rename),
            await client.post(f'{item}/delete', headers=member, json=delete),
        ):
            assert_contract_error(denied, 403, 'FORBIDDEN')

        created = await client.post(url, headers=admin, json={'name': '  QA\t  도구 '})
        assert created.json() == {'id': created.json()['id'], 'name': 'QA 도구', 'tcCount': 0}
        for taken in ('qa 도구', 'QA도구'):
            response = await client.post(url, headers=admin, json={'name': taken})
            assert_contract_error(response, 409, 'CATEGORY_NAME_TAKEN')
        assert (await client.post(url, headers=admin, json={'name': '가' * 50})).status_code == 201
        for invalid in ('가' * 51, ' \t ', 'a\x00', 5):
            assert_contract_error(await client.post(url, headers=admin, json={'name': invalid}), 422, 'INVALID_PAYLOAD')
        unpaired = await client.post(
            url, headers=admin | {'content-type': 'application/json'}, content=b'{"name":"\\ud800"}'
        )
        assert_contract_error(unpaired, 422, 'INVALID_PAYLOAD')
        assert (await client.post(f'{other.root}/tc-categories', headers=admin, json={'name': 'QA 도구'})).is_success

        foreign = f'{url}/{other.ids[_VECTOR_A]}'
        assert_contract_error(await client.put(foreign, headers=admin, json=rename), 404, 'NOT_FOUND')
        assert_contract_error(await client.post(f'{foreign}/delete', headers=admin, json=delete), 404, 'NOT_FOUND')
        duplicate = await project.rename(_VECTOR_A, '결 제', '주문')
        assert_contract_error(duplicate, 409, 'CATEGORY_NAME_TAKEN')
        case = await project.case()
        assert_contract_error(await project.save(case, categoryIds=[other.ids[_VECTOR_A]]), 404, 'NOT_FOUND')

        assert (await client.put(f'{API}/users/{member_id}/role', headers=admin, json={'role': 'admin'})).is_success
        promoted = await issue_session_headers(isolated_db, member_id)
        assert (await client.put(f'{API}/users/{member_id}/role', headers=admin, json={'role': 'user'})).is_success
        revoked = await client.post(url, headers=promoted, json={'name': '회수 뒤'})
        assert revoked.status_code in (401, 403)
        assert '회수 뒤' not in {name for name, _ in (await project.categories()).values()}


async def test_rename_keeps_revisions_and_numbered_reads_keep_saved_names(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Show the new name everywhere current, without a new TC revision, and the saved name by number."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        case = await project.case(_VECTOR_A)
        renamed = await project.rename(_VECTOR_A, '주문서', '주문')
        assert renamed.json() == {'id': project.ids[_VECTOR_A], 'name': '주문서', 'tcCount': 1}
        assert (await project.rename(_VECTOR_A, ' 주문서 ', '주문서')).status_code == 200
        assert_contract_error(await project.rename(_VECTOR_A, '발주', '주문'), 409, 'STALE_REVISION')

        current = await project.read(case)
        assert (current['revision'], current['savedAt']) == (1, case['savedAt'])
        assert current['categories'] == [{'id': project.ids[_VECTOR_A], 'name': '주문서'}]
        assert (await project.read(case, 1))['categories'] == [{'id': project.ids[_VECTOR_A], 'name': '주문'}]
        unchanged = await project.save(case)
        assert unchanged.json()['revision'] == 1
        changed = await project.save(case, categoryIds=project.selected([_VECTOR_A, _VECTOR_B]))
        assert changed.json()['revision'] == 2
        assert {item['name'] for item in (await project.read(case, 2))['categories']} == {'주문서', '결제'}
        options = (await client.get(f'{project.root}/round-options', headers=admin)).json()
        assert {item['name'] for item in options['categories']} == {'주문서', '결제', '배송'}
        assert options['cases'][0]['categoryIds'] == project.selected([_VECTOR_A, _VECTOR_B])
    assert [(event, details.get('name')) for event, details in await _category_events(isolated_db)] == [
        *[('tc_category_created', name) for name in _NAMES.values()],
        ('tc_category_renamed', '주문서'),
    ]


@pytest.mark.parametrize(('current', 'fields', 'expected', 'changed'), CASES['case_categories'])
async def test_case_category_sets(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    current: list[str] | None,
    fields: dict[str, list[str]],
    expected: list[str],
    *,
    changed: bool,
) -> None:
    """Treat the selection as a set, keep it when omitted and clear it when empty."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        sent: dict[str, Any] = {key: [project.ids[vector] for vector in value] for key, value in fields.items()}
        if current is None:
            response = await client.post(
                f'{project.root}/test-cases', headers=admin | {'Idempotency-Key': str(uuid4())}, json=_case(**sent)
            )
            assert response.status_code == 201
            assert (response.json()['categoryIds'] != []) is changed
        else:
            response = await project.save(await project.case(*current), **sent)
            assert response.json()['revision'] == (2 if changed else 1)
        assert response.json()['categoryIds'] == project.selected(expected)


_TOOL = {'name': '확인 도구', 'purpose': '확인', 'requiresBrowserSession': False, 'bodyMarkdown': '연다.'}


async def _pins(isolated_db: async_sessionmaker[AsyncSession], case_id: str) -> list[tuple[int, int]]:
    async with isolated_db() as db:
        rows = await db.execute(
            text('SELECT revision, tool_revision FROM tc_revision_tool WHERE tc_id = :tc ORDER BY revision'),
            {'tc': UUID(case_id)},
        )
        return [(revision, tool_revision) for revision, tool_revision in rows]


async def test_category_only_save_keeps_pinned_tools(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Copy the base revision's Tool pins when only the categories differ and pin the latest otherwise."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        tool = (await client.post(f'{project.root}/tools', headers=admin, json=_TOOL)).json()
        case = await project.case(fields={'toolIds': [tool['id']]})
        changed = _TOOL | {'bodyMarkdown': '다시 연다.', 'expectedRevision': 1}
        assert (await client.put(f'{project.root}/tools/{tool["id"]}', headers=admin, json=changed)).is_success

        kept = await project.save(case, toolIds=[tool['id']], categoryIds=project.selected([_VECTOR_A]))
        assert kept.json()['revision'] == 2
        assert kept.json()['steps'] == case['steps']
        assert await _pins(isolated_db, case['id']) == [(1, 1), (2, 1)]

        edited = await project.save(kept.json(), toolIds=[tool['id']], categoryIds=[], outlineMarkdown='개요도 고친다.')
        assert edited.json()['revision'] == 3
        assert await _pins(isolated_db, case['id']) == [(1, 1), (2, 1), (3, 2)]


async def test_case_category_limits(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Accept ten categories and refuse an eleventh or the same ID twice."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        url = f'{project.root}/tc-categories'
        extra = [(await client.post(url, headers=admin, json={'name': f'분류 {n}'})).json()['id'] for n in range(8)]
        ids = [*project.ids.values(), *extra]
        cases = f'{project.root}/test-cases'
        saved = await client.post(
            cases, headers=admin | {'Idempotency-Key': str(uuid4())}, json=_case(categoryIds=ids[:10])
        )
        assert len(saved.json()['categoryIds']) == 10
        for refused in (ids, [ids[0], ids[0].upper()], None, ids[0]):
            response = await client.post(
                cases, headers=admin | {'Idempotency-Key': str(uuid4())}, json=_case(categoryIds=refused)
            )
            assert_contract_error(response, 422, 'INVALID_PAYLOAD')


async def _change_before_confirmation(
    project: Project, before: str, second: dict, third: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply what happens between the administrator's confirmation and the deletion."""
    renames = {'unrelated_rename': (_VECTOR_C, '발송', '배송'), 'renamed': (_VECTOR_A, '주문서', '주문')}
    saves: dict[str, list[tuple[dict, list[str]]]] = {
        'removed_one': [(second, [])],
        'added_one': [(third, [project.ids[_VECTOR_C]])],
        'same_count_swap': [(second, []), (third, [project.ids[_VECTOR_A]])],
    }
    if before in renames:
        assert (await project.rename(*renames[before])).is_success
    for case, ids in saves.get(before, []):
        assert (await project.save(case, categoryIds=ids)).is_success
    if before == 'audit_failure':
        insert = audit_crud.insert_event

        def unusable(db: AsyncSession, event: Audit) -> None:
            # The missing source violates NOT NULL, so PostgreSQL refuses the audit row.
            setattr(event, 'source', None)  # ruff:ignore[set-attr-with-constant]
            insert(db, event)

        monkeypatch.setattr(audit_crud, 'insert_event', unusable)


@pytest.mark.parametrize(('target', 'name', 'count', 'before', 'outcome', 'written'), CASES['category_deletions'])
async def test_category_deletion(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    name: str,
    count: int,
    before: str,
    outcome: str,
    written: int,
) -> None:
    """Delete only what the administrator confirmed, one new revision per TC, or change nothing."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        tool_body = {'name': '검색', 'purpose': '조회', 'requiresBrowserSession': False, 'bodyMarkdown': '1'}
        tool = (await client.post(f'{project.root}/tools', headers=admin, json=tool_body)).json()['id']
        steps = [{'title': '열기', 'bodyMarkdown': '연다.'}, {'title': '확인', 'bodyMarkdown': '본다.'}]
        first = await project.case(_VECTOR_A, _VECTOR_B, fields={'name': '첫째', 'steps': steps, 'toolIds': [tool]})
        second = await project.case(_VECTOR_A, fields={'name': '둘째'})
        third = await project.case(fields={'name': '셋째'})
        # The deletion must keep the Tool revision the TC pinned, not the latest one.
        await client.put(
            f'{project.root}/tools/{tool}',
            headers=admin,
            json=tool_body | {'expectedRevision': 1, 'purpose': '새 용도'},
        )
        await _change_before_confirmation(project, before, second, third, monkeypatch)
        cases = [first, second, third]
        previous = [await project.read(case) for case in cases]
        revisions = await _revision_count(isolated_db)
        listed = await project.categories()

        response = await project.delete(target, name, count)

        assert await _revision_count(isolated_db) == revisions + written
        removed = project.ids[target]
        if outcome != 'ok':
            assert_contract_error(response, 503 if outcome == 'UNAVAILABLE' else 409, outcome)
            assert await project.categories() == listed
            assert [await project.read(case) for case in cases] == previous
            assert 'tc_category_deleted' not in [event for event, _ in await _category_events(isolated_db)]
            return
        assert response.json() == {'removedCount': written}
        assert removed not in await project.categories()
        events = await _category_events(isolated_db)
        assert (events[-1][0], events[-1][1]['name'], events[-1][1]['removedCount']) == (
            'tc_category_deleted',
            name,
            written,
        )
        for case, old in zip(cases, previous, strict=True):
            new = await project.read(case)
            if removed not in old['categoryIds']:
                assert new == old
                continue
            assert new['revision'] == old['revision'] + 1
            assert new['categoryIds'] == [item for item in old['categoryIds'] if item != removed]
            for kept in ('name', 'outlineMarkdown', 'exclusiveRun', 'steps', 'toolIds'):
                assert new[kept] == old[kept]
            assert removed in (await project.read(case, old['revision']))['categoryIds']
        listing = (await client.get(f'{project.root}/test-cases', headers=admin)).json()
        assert next(row for row in listing if row['id'] == first['id'])['tools'] == [{'id': tool, 'name': '검색'}]
        async with isolated_db() as db:
            pins = await db.execute(
                text('SELECT revision, tool_revision FROM tc_revision_tool WHERE tc_id = :tc ORDER BY revision'),
                {'tc': UUID(first['id'])},
            )
            assert {tool_revision for _, tool_revision in pins} == {1}
        assert_contract_error(await project.delete(target, name, count), 409, 'CATEGORY_DELETED')
        assert await _revision_count(isolated_db) == revisions + written
        again = await client.post(f'{project.root}/tc-categories', headers=admin, json={'name': name})
        assert again.status_code == 201 and again.json()['id'] != removed


@pytest.mark.parametrize(('base', 'latest', 'selected', 'outcome'), CASES['category_save_after_delete'])
async def test_save_after_category_deletion(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    base: int,
    latest: int,
    selected: list[str],
    outcome: str,
) -> None:
    """Report a moved revision first, then a selection that names a deleted category."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        case = await project.case(_VECTOR_B)
        case = (await project.save(case, categoryIds=project.selected([_VECTOR_A, _VECTOR_B]))).json()
        if latest == base:
            case = (await project.save(case, categoryIds=project.selected([_VECTOR_B]))).json()
            assert (await project.delete(_VECTOR_A, '주문', 0)).is_success
        else:
            assert (await project.delete(_VECTOR_A, '주문', 1)).is_success
        assert (await project.read(case))['revision'] == latest
        response = await project.save(case | {'revision': base}, categoryIds=project.selected(selected))
        if outcome == 'ok':
            assert response.json()['categoryIds'] == project.selected(selected)
        else:
            assert_contract_error(response, 409, outcome)
            assert (await project.read(case))['revision'] == latest


async def _writer(isolated_db: async_sessionmaker[AsyncSession], email: str, role: str) -> tuple[UUID, dict[str, str]]:
    async with isolated_db.begin() as db:
        account = await add_human(db, email=email, hashed_password='fixture', role=role)
    return account, await issue_session_headers(isolated_db, account)


@pytest.mark.parametrize('order', ['delete_first', 'save_first'])
@pytest.mark.parametrize('operation', ['keep', 'select'])
async def test_category_deletion_and_case_save_serialize(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], order: str, operation: str
) -> None:
    """Match the result to whichever of the deletion and the save committed first."""
    admin = await issue_session_headers(isolated_db, administrator)
    member_id, member = await _writer(isolated_db, 'writer@example.org', 'user')
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        await client.put(
            f'{API}/users/{member_id}/projects',
            headers=admin,
            json={'expectedProjectIds': [], 'projectIds': [project.id]},
        )
        holder = await project.case(_VECTOR_A, fields={'name': '기존'})
        if operation == 'keep':
            edited, fields, count = holder, {'outlineMarkdown': '고침'}, 1
        else:
            # The form newly selects the category that is being deleted.
            edited, fields = await project.case(fields={'name': '선택'}), {'categoryIds': [project.ids[_VECTOR_A]]}
            count = 1

        def save() -> Coroutine[Any, Any, httpx.Response]:
            body = _case(edited['name'], steps=edited['steps'], expectedRevision=1) | fields
            return client.put(f'{project.root}/test-cases/{edited["id"]}', headers=member, json=body)

        def delete() -> Coroutine[Any, Any, httpx.Response]:
            return project.delete(_VECTOR_A, '주문', count)

        senders = (delete, save) if order == 'delete_first' else (save, delete)
        results = await ordered_behind_project_lock(isolated_db, project.id, *senders)
        deleted, saved = results if order == 'delete_first' else results[::-1]

        if order == 'delete_first':
            assert deleted.json() == {'removedCount': 1}
            assert_contract_error(saved, 409, 'STALE_REVISION' if operation == 'keep' else 'CATEGORY_DELETED')
        elif operation == 'keep':
            assert (saved.json()['revision'], deleted.json()) == (2, {'removedCount': 1})
            latest = await project.read(holder)
            assert (latest['revision'], latest['outlineMarkdown'], latest['categoryIds']) == (3, '고침', [])
        else:
            assert saved.status_code == 200
            assert_contract_error(deleted, 409, 'STALE_REVISION')
            assert project.ids[_VECTOR_A] in await project.categories()


async def test_concurrent_registration_of_one_name(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Register one of two equal names submitted at the same time by two administrators."""
    admin = await issue_session_headers(isolated_db, administrator)
    _, other = await _writer(isolated_db, 'second@example.org', 'admin')
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        url = f'{project.root}/tc-categories'
        responses = await ordered_behind_project_lock(
            isolated_db,
            project.id,
            lambda: client.post(url, headers=admin, json={'name': 'QA 도구'}),
            lambda: client.post(url, headers=other, json={'name': 'qa도구'}),
        )
        assert responses[0].status_code == 201
        assert_contract_error(responses[1], 409, 'CATEGORY_NAME_TAKEN')


async def test_category_storage_constraints(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Refuse a link across projects or revisions and two active categories with one key."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        project = await Project.create(client, admin)
        other = await Project.create(client, admin, 'QB')
        case = await project.case(_VECTOR_A)
        foreign = await other.case()
    link = {
        'project_id': UUID(project.id),
        'tc_id': UUID(case['id']),
        'revision': 1,
        'category_id': UUID(project.ids[_VECTOR_B]),
        'category_name_at_save': '결제',
    }
    async with isolated_db.begin() as db:
        db.add(CaseCategory(**link))
    refused = [
        link | {'category_id': UUID(other.ids[_VECTOR_B])},
        link | {'tc_id': UUID(foreign['id'])},
        link | {'category_id': UUID(project.ids[_VECTOR_C]), 'revision': 2},
        link | {'category_id': UUID(project.ids[_VECTOR_C]), 'category_name_at_save': ''},
        link,
    ]
    rows: list[CaseCategory | TcCategory] = [CaseCategory(**values) for values in refused]
    rows.extend((
        TcCategory(id=uuid4(), project_id=UUID(project.id), name='새 주문', name_key='주문'),
        TcCategory(id=uuid4(), project_id=UUID(project.id), name='가' * 51, name_key='긴'),
    ))
    for row in rows:
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                db.add(row)
    async with isolated_db() as db:
        assert await db.scalar(select(func.count()).select_from(CaseHead)) == 2
