from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import select

from backend.app.catalog.model import TestCase as CaseHead
from backend.app.catalog.model import TestCaseRevision as CaseRevision
from backend.app.catalog.model import Tool
from backend.app.catalog.model import ToolRevision as ToolRevision
from backend.app.catalog.service import projects
from backend.app.proposal.model import Proposal
from backend.app.user.model import Account, AccountProject
from backend.app.user.service import add_human, normalize_human_email
from tests.support.console_accounts import API, client_for_console, issue_session_headers

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'catalog_detail_revision.yaml').read_text(encoding='utf-8')
)['catalog_saved_revision']
_ACCOUNTS = _VECTORS['accounts']
_STEPS = _VECTORS['steps']
_READS = _VECTORS['reads']
_CASE: dict[str, object] = {
    'name': '확인',
    'outlineMarkdown': '개요 1',
    'exclusiveRun': False,
    'steps': [{'title': '열기', 'bodyMarkdown': '연다.'}],
}
_TOOL: dict[str, object] = {
    'name': '검색',
    'purpose': '용도 1',
    'requiresBrowserSession': False,
    'bodyMarkdown': '사용법',
}


def _bodies(entity: str) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    if entity == 'tc':
        second: dict[str, object] = _CASE | {
            'outlineMarkdown': '개요 2',
            'steps': [{'title': '열기', 'bodyMarkdown': '연다.', 'stepNo': 1}],
        }
        third: dict[str, object] = _CASE | {
            'outlineMarkdown': '개요 3',
            'steps': [{'title': '열기', 'bodyMarkdown': '연다.', 'stepNo': 1}],
        }
        return _CASE, second, third
    second: dict[str, object] = _TOOL | {'purpose': '용도 2'}
    third: dict[str, object] = _TOOL | {'purpose': '용도 3'}
    return _TOOL, second, third


def _collection(entity: str) -> str:
    return 'test-cases' if entity == 'tc' else 'tools'


def _assert_utc(value: str, expected: datetime) -> None:
    assert value.endswith('Z')
    assert datetime.fromisoformat(value.removesuffix('Z') + '+00:00') == expected


async def _stored_revision(db: AsyncSession, entity: str, item_id: UUID, revision: int) -> tuple[UUID, datetime]:
    if entity == 'tc':
        row = await db.execute(
            select(CaseRevision.created_by, CaseRevision.created_at).where(
                CaseRevision.tc_id == item_id, CaseRevision.revision == revision
            )
        )
    else:
        row = await db.execute(
            select(ToolRevision.created_by, ToolRevision.created_at).where(
                ToolRevision.tool_id == item_id, ToolRevision.revision == revision
            )
        )
    created_by, created_at = row.one()
    return created_by, created_at


@pytest.mark.parametrize('entity', ['tc', 'tool'])
async def test_catalog_saved_revision_sequence(  # ruff:ignore[complex-structure]
    entity: str, administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Expose revision saver and DB time through HTTP across save, approval and read paths."""
    assert administrator
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='Saved revision')
        account_ids: dict[str, UUID] = {}
        for name, spec in _ACCOUNTS.items():
            account_id = await add_human(db, email=spec['email'], hashed_password='fixture', role='user')
            account_ids[name] = account_id
            db.add(AccountProject(account_id=account_id, project_id=project.id))
        author_id = uuid4()
        db.add(Account(id=author_id, owner_id=account_ids['writer'], kind='author'))
    email_ids = {spec['email']: account_ids[name] for name, spec in _ACCOUNTS.items()}
    headers = {name: await issue_session_headers(isolated_db, account_id) for name, account_id in account_ids.items()}
    first_body, second_body, third_body = _bodies(entity)
    collection = _collection(entity)
    root = f'{API}/projects/{project.id}/{collection}'
    item_id: UUID | None = None
    item_key: str | None = None
    proposal_id: UUID | None = None
    current_revision = 0
    approval_saved_at: datetime | None = None
    last_saved_at: str | None = None

    async with client_for_console() as client:
        for action, actor, _request_time, revision, email, _saved_at in _STEPS:
            if action == 'create':
                response = await client.post(
                    root, headers=headers[actor] | {'Idempotency-Key': str(uuid4())}, json=first_body
                )
                assert response.status_code == 201
                body = response.json()
                item_id = UUID(body['id'])
                item_key = body['key']
            elif action == 'approve':
                assert item_id is not None and item_key is not None
                async with isolated_db.begin() as db:
                    prop = Proposal(
                        id=uuid4(),
                        project_id=project.id,
                        proposal_key='P-1',
                        author_id=author_id,
                        submitter_kind='author_agent',
                        origin_round_id=None,
                        entity=entity,
                        operation='update',
                        target_id=item_id,
                        target_key=item_key,
                        base_revision=current_revision,
                        replacement=second_body,
                        reason='저장자 확인',
                        submitted_at=datetime.now(UTC),
                        state='pending',
                    )
                    db.add(prop)
                    await db.flush()
                    proposal_id = prop.id
                response = await client.post(
                    f'{API}/proposals/{proposal_id}/decision',
                    headers=headers[actor] | {'Idempotency-Key': 'catalog-saved-revision'},
                    json={'decision': 'approve'},
                )
                assert response.status_code == 200
                decision = response.json()
                assert decision['state'] == 'approved'
                assert decision['applied']['revision'] == revision
                response = await client.get(f'{root}/{item_id}', headers=headers[actor])
                assert response.status_code == 200
                body = response.json()
            else:
                assert item_id is not None
                payload = (second_body if action == 'unchanged' else third_body) | {
                    'expectedRevision': revision if action == 'unchanged' else revision - 1
                }
                response = await client.put(f'{root}/{item_id}', headers=headers[actor], json=payload)
                assert response.status_code == 200
                body = response.json()

            assert body['revision'] == revision
            assert body['savedByEmail'] == email
            assert item_id is not None
            async with isolated_db() as db:
                created_by, created_at = await _stored_revision(db, entity, item_id, revision)
            assert created_by == email_ids[email]
            _assert_utc(body['savedAt'], created_at)
            if action == 'approve':
                approval_saved_at = created_at
            if action == 'unchanged':
                assert approval_saved_at is not None
                assert created_at == approval_saved_at
                _assert_utc(body['savedAt'], approval_saved_at)
            last_saved_at = body['savedAt']
            current_revision = revision

        assert item_id is not None and proposal_id is not None
        async with isolated_db.begin() as db:
            for name, spec in _ACCOUNTS.items():
                if spec['status'] == 'disabled':
                    account = await db.get_one(Account, account_ids[name])
                    account.status = 'disabled'
            head = await db.get_one(CaseHead if entity == 'tc' else Tool, item_id)
            assert head.head_revision == current_revision

        for query, email, _saved_at, _not_current in _READS:
            response = await client.get(f'{root}/{item_id}', headers=headers['editor'], params=query)
            assert response.status_code == 200
            body = response.json()
            revision = query.get('rev', current_revision)
            assert body['revision'] == revision
            assert body['savedByEmail'] == email
            async with isolated_db() as db:
                _created_by, created_at = await _stored_revision(db, entity, item_id, revision)
            _assert_utc(body['savedAt'], created_at)
            if revision == 2:
                assert approval_saved_at is not None
                assert created_at == approval_saved_at
                _assert_utc(body['savedAt'], approval_saved_at)

        if entity == 'tc':
            listed = await client.get(root, headers=headers['editor'])
            assert listed.status_code == 200
            (row,) = listed.json()
            assert last_saved_at is not None
            assert row['updatedAt'] == last_saved_at

        detail = await client.get(f'{API}/proposals/{proposal_id}', headers=headers['editor'])
        assert detail.status_code == 200
        proposal_body = detail.json()
        expected_snapshot_keys = (
            {
                'id',
                'key',
                'revision',
                'name',
                'outlineMarkdown',
                'exclusiveRun',
                'categoryIds',
                'categories',
                'steps',
                'toolIds',
            }
            if entity == 'tc'
            else {'id', 'key', 'revision', 'name', 'purpose', 'requiresBrowserSession', 'bodyMarkdown'}
        )
        for snapshot in (proposal_body['base'], proposal_body['current']):
            assert set(snapshot) == expected_snapshot_keys


@pytest.mark.parametrize('entity', ['tc', 'tool'])
@pytest.mark.parametrize('raw_email', ['ß\u0301@example.org', 'a@' + 'ß' * 32 + '.org'])
async def test_catalog_saved_email_preserves_email_norm(
    entity: str, raw_email: str, administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Round-trip account emails through save and read without re-normalizing them."""
    assert administrator
    stored_email = normalize_human_email(raw_email)
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='Email format')
        writer = await add_human(db, email=stored_email, hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=writer, project_id=project.id))
    headers = await issue_session_headers(isolated_db, writer)
    root = f'{API}/projects/{project.id}/{_collection(entity)}'
    async with client_for_console() as client:
        created = await client.post(root, headers=headers | {'Idempotency-Key': str(uuid4())}, json=_bodies(entity)[0])
        assert created.status_code == 201
        body = created.json()
        assert body['savedByEmail'] == stored_email
        for query in ({}, {'rev': 1}):
            response = await client.get(f'{root}/{body["id"]}', headers=headers, params=query)
            assert response.status_code == 200
            assert response.json()['savedByEmail'] == stored_email
