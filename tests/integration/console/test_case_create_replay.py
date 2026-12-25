from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest

from sqlalchemy import delete, func, select, update

from backend.app.catalog.model import TcCategory
from backend.app.catalog.model import TestCase as CaseHead
from backend.app.catalog.service import projects
from backend.app.system.model import RequestReplay
from backend.app.user.model import AccountPermission, AccountProject
from backend.app.user.service import add_human
from tests.support.catalog_contract import CASES
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers
from tests.support.daemon_person import with_pc
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_KEYS = {'same': {'Idempotency-Key': 'K1'}, 'new': {'Idempotency-Key': 'K2'}, 'blank': {'Idempotency-Key': ' '}}
_SETTINGS = {'provider': 'claude', 'model': 'mock-exec', 'reasoningEffort': None}


class Writer:
    """A member of two projects who creates TCs, and the administrator who manages the first one's category."""

    def __init__(self, client: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.client = client
        self.sessions = sessions
        self.id: UUID
        self.headers: dict[str, str]
        self.admin: dict[str, str]
        self.project: str
        self.other: str
        self.category: str

    @classmethod
    async def create(
        cls, client: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession], administrator: UUID
    ) -> Writer:
        writer = cls(client, sessions)
        async with sessions.begin() as db:
            writer.id = await add_human(db, email='writer@example.org', hashed_password='fixture', role='user')
            ids = [(await projects.create_project(db, key=key, name=key)).id for key in ('QA', 'QB')]
            db.add_all(AccountProject(account_id=writer.id, project_id=project) for project in ids)
        writer.project, writer.other = map(str, ids)
        writer.headers = await issue_session_headers(sessions, writer.id)
        writer.admin = await issue_session_headers(sessions, administrator)
        url = f'{API}/projects/{writer.project}/tc-categories'
        category = await client.post(url, headers=writer.admin, json={'name': '주문'})
        assert category.status_code == 201
        writer.category = category.json()['id']
        return writer

    def body(self) -> dict[str, Any]:
        return {
            'name': '확인',
            'outlineMarkdown': '',
            'exclusiveRun': False,
            'categoryIds': [self.category],
            'toolIds': [],
            'steps': [{'title': '열기', 'bodyMarkdown': '연다.', 'stepNo': None}],
        }

    async def send(self, body: dict[str, Any], key: str, *, project: str | None = None) -> httpx.Response:
        url = f'{API}/projects/{project or self.project}/test-cases'
        return await self.client.post(url, headers=self.headers | _KEYS.get(key, {}), json=body)

    async def cases(self) -> int:
        async with self.sessions() as db:
            return await db.scalar(select(func.count()).select_from(CaseHead)) or 0

    async def mark_category(self, deleted_at: datetime | None) -> None:
        async with self.sessions.begin() as db:
            await db.execute(
                update(TcCategory).where(TcCategory.id == UUID(self.category)).values(deleted_at=deleted_at)
            )


async def _send_earlier(writer: Writer, earlier: str | None, clock: list[datetime]) -> dict[str, Any] | None:
    """Send the request that came before with the same key, and return the TC it created."""
    if earlier == 'saved':
        first = await writer.send(writer.body(), 'same')
        assert first.status_code == 201
        return first.json()
    if earlier == 'refused':
        # Refused after the key is looked up, and accepted once the category is back.
        await writer.mark_category(datetime.now(UTC))
        assert_contract_error(await writer.send(writer.body(), 'same'), 409, 'CATEGORY_DELETED')
        await writer.mark_category(None)
    elif earlier == 'profile_saved':
        person = await with_pc(writer.client, writer.sessions, writer.id, clock)
        await person.connect()
        profile = await person.profile('tc_default')
        saved = await person.save(profile['profileId'], 0, _SETTINGS, key=_KEYS['same']['Idempotency-Key'])
        assert saved.status_code == 200
    return None


async def _reach(writer: Writer, state: str, first: dict[str, Any] | None) -> None:
    """Change what the contract row says happened since the earlier request."""
    root = f'{API}/projects/{writer.project}'
    if state == 'case_edited':
        assert first is not None
        body = writer.body() | {'name': '고침', 'steps': first['steps'], 'expectedRevision': 1}
        edited = await writer.client.put(f'{root}/test-cases/{first["id"]}', headers=writer.headers, json=body)
        assert edited.json()['revision'] == 2
    elif state == 'category_deleted':
        body = {'expectedName': '주문', 'expectedTcCount': int(first is not None)}
        url = f'{root}/tc-categories/{writer.category}/delete'
        assert (await writer.client.post(url, headers=writer.admin, json=body)).is_success
    elif state == 'lost_write':
        async with writer.sessions.begin() as db:
            db.add(AccountPermission(account_id=writer.id, code='console.qa.write', effect='deny'))
    elif state == 'unassigned':
        async with writer.sessions.begin() as db:
            await db.execute(delete(AccountProject).where(AccountProject.account_id == writer.id))


@pytest.mark.parametrize(
    ('earlier', 'key', 'content', 'state', 'status', 'result', 'added'), CASES['case_create_replay']
)
async def test_creating_a_case_again_follows_the_contract_table(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    clock: list[datetime],
    earlier: str | None,
    key: str,
    content: str,
    state: str,
    status: int,
    result: str,
    added: int,
) -> None:
    """Return the first revision for the same request and create a TC only when the key has none."""
    async with client_for_console() as client:
        writer = await Writer.create(client, isolated_db, administrator)
        first = await _send_earlier(writer, earlier, clock)
        await _reach(writer, state, first)
        body = writer.body()
        if content == 'defaults_omitted':
            del body['toolIds'], body['steps'][0]['stepNo']
        elif content == 'body_changed':
            body['name'] = '다른 이름'
        before = await writer.cases()

        response = await writer.send(body, key, project=writer.other if content == 'other_project' else None)

        if status >= 400:
            assert_contract_error(response, status, result)
        else:
            assert response.status_code == status
            assert response.json()['revision'] == 1
            assert (response.json() == first) is (result == 'revision_1')
        assert await writer.cases() - before == added


async def test_two_identical_creations_sent_together_create_one_case(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """The second request waits for the first and gets its TC, even if it spells the project ID differently."""
    async with client_for_console() as client:
        writer = await Writer.create(client, isolated_db, administrator)
        first, second = await ordered_behind_row_lock(
            isolated_db,
            'account',
            writer.id,
            lambda: writer.send(writer.body(), 'same'),
            lambda: writer.send(writer.body(), 'same', project=writer.project.upper()),
        )
        assert (first.status_code, second.status_code) == (201, 201)
        assert first.json() == second.json()
        assert await writer.cases() == 1
    async with isolated_db() as db:
        stored = (await db.scalars(select(RequestReplay))).one()
    # Deleting a project will find these rows by the project ID in the operation.
    assert stored.operation == f'POST {API}/projects/{writer.project}/test-cases'
    assert (stored.proposal_id, stored.round_id, stored.result) == (None, None, {'caseId': first.json()['id']})
