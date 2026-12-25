import asyncio

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import delete, event, select, text
from sqlalchemy.exc import DBAPIError

from backend.app.catalog import model as catalog_model
from backend.app.catalog.service import projects, test_cases, tools
from backend.app.console.service import proposals as console_proposals
from backend.app.console.service import write_access
from backend.app.proposal.crud import proposals as proposals_crud
from backend.app.proposal.model import Proposal, ProposalDecision
from backend.app.proposal.service import decisions
from backend.app.system.model import Audit, RequestReplay
from backend.app.user.model import Account, AccountPermission, AccountProject, WebSession
from backend.app.user.service import add_human, sessions
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration
_FIXTURES = Path(__file__).parents[2] / 'fixtures' / 'contracts'
_CONTRACT = yaml.safe_load((_FIXTURES / 'proposal_decisions.yaml').read_text(encoding='utf-8'))
_REV_ROWS = yaml.safe_load((_FIXTURES / 'catalog_detail_revision.yaml').read_text(encoding='utf-8'))[
    'catalog_detail_revision'
]
_TOOL = _CONTRACT['fixtures']['tool']
_CASE = _CONTRACT['fixtures']['case']


@dataclass(frozen=True)
class ProjectActors:
    project: UUID
    writer: UUID
    author: UUID
    personal: UUID


@pytest.fixture
async def project_actors(administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]) -> ProjectActors:
    """Prepare a project, one assigned writer, the submitting author and an independent administrator."""
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='Proposal project')
        writer = await add_human(db, email='decider@example.org', hashed_password='fixture', role='user')
        author = await add_human(db, email='submitter@example.org', hashed_password='fixture', role='user')
        personal = uuid4()
        db.add_all([
            AccountProject(account_id=writer, project_id=project.id),
            AccountProject(account_id=author, project_id=project.id),
            Account(id=personal, owner_id=author, kind='author'),
        ])
    return ProjectActors(project.id, writer, author, personal)


async def _asset(db: AsyncSession, actors: ProjectActors, entity: str, head: int) -> tuple[UUID, str]:
    if entity == 'tool':
        item = await tools.create_tool(
            db, actors.project, tools.ToolContent(_TOOL['name'], 'Baseline 1', True, 'Seed'), actor_id=actors.writer
        )
        await db.flush()
        for version in range(2, head + 1):
            updated = await tools.update_tool(
                db,
                actors.project,
                item.id,
                tools.ToolContent(_TOOL['name'], f'Baseline {version}', True, 'Seed'),
                actor_id=actors.writer,
                expected_revision=version - 1,
            )
            assert updated
            await db.flush()
    else:
        item = await test_cases.create_case(
            db,
            actors.project,
            test_cases.CaseContent('Current', 'Baseline 1', False, (test_cases.Step('Step', 'Seed'),), ()),
            actor_id=actors.writer,
        )
        await db.flush()
        for version in range(2, head + 1):
            updated_case = await test_cases.update_case(
                db,
                actors.project,
                item.id,
                test_cases.CaseContent(
                    'Current', f'Baseline {version}', False, (test_cases.Step('Step', 'Seed', 1),), ()
                ),
                actor_id=actors.writer,
                expected_revision=version - 1,
            )
            assert updated_case
            await db.flush()
    return item.id, item.key


async def _seed_proposal(
    db: AsyncSession,
    actors: ProjectActors,
    entity: str = 'tc',
    operation: str = 'create',
    base: int | None = None,
    head: int | None = None,
    state: str = 'pending',
    *,
    review: bool = False,
    proposal_key: str = 'P-1',
    existing_target: tuple[UUID, str] | None = None,
) -> Proposal:
    target, target_key = existing_target or (
        await _asset(db, actors, entity, head) if head is not None else (None, None)
    )
    proposal = Proposal(
        id=uuid4(),
        project_id=actors.project,
        proposal_key=proposal_key,
        author_id=actors.personal,
        submitter_kind='review_agent' if review else 'author_agent',
        origin_round_id=uuid4() if review else None,
        entity=entity,
        operation=operation,
        target_id=target,
        target_key=target_key,
        base_revision=base,
        replacement=_TOOL if entity == 'tool' else _CASE,
        reason='제출 이유',
        submitted_at=sessions.now_utc(),
        state=state,
    )
    db.add(proposal)
    await db.flush()
    if state != 'pending':
        db.add(
            ProposalDecision(
                proposal_id=proposal.id,
                actor_id=actors.writer,
                decided_at=sessions.now_utc(),
                rejection_reason='기존 거절' if state == 'rejected' else None,
                applied_id=(target or uuid4()) if state == 'approved' else None,
                applied_key=(target_key or 'QA-001') if state == 'approved' else None,
                applied_revision=(head or 1) if state == 'approved' else None,
            )
        )
    return proposal


def _decision_path(proposal_id: UUID) -> str:
    return f'{API}/proposals/{proposal_id}/decision'


async def _read_with_statements(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> tuple[list[str], dict]:
    """Read a console URL and record every executed SQL statement."""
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
    return statements, response.json()


def _email_queries(statements: list[str]) -> int:
    return sum(statement.startswith('SELECT account.id, account.email_norm') for statement in statements)


@pytest.mark.parametrize(
    (
        'entity',
        'operation',
        'base',
        'head',
        'state',
        'body',
        'condition',
        'status',
        'code',
        'final_state',
        'revision',
        'event',
    ),
    [
        pytest.param(*case, marks=pytest.mark.fresh_db) if case[6] == 'audit_failure' else case
        for case in _CONTRACT['decisions']
    ],
)
async def test_decision_contract(
    project_actors: ProjectActors,
    isolated_db: async_sessionmaker[AsyncSession],
    entity: str,
    operation: str,
    base: int | None,
    head: int | None,
    state: str,
    body: dict[str, str],
    condition: str,
    status: int,
    code: str | None,
    final_state: str,
    revision: int | None,
    event: str | None,
) -> None:
    """Apply the contract's approval, rejection, stale and rollback vectors through HTTP."""
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors, entity, operation, base, head, state)
        if condition == 'blank_usage':
            proposal.replacement = _TOOL | {'bodyMarkdown': ''}
        if condition == 'name_taken':
            await _asset(db, project_actors, 'tool', 1)
        elif condition == 'audit_failure':
            await db.execute(text("ALTER TABLE audit ADD CHECK (event <> 'proposal_approved')"))
    headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'decision-attempt'}
    async with client_for_console() as client:
        response = await client.post(_decision_path(proposal.id), headers=headers, json=body)
    if code is not None:
        assert_contract_error(response, status, code)
    else:
        assert response.status_code == status
        result = response.json()
        assert result['proposalId'] == str(proposal.id) and result['state'] == final_state
        assert result['decidedBy'] == str(project_actors.writer)
        assert 'decidedByEmail' not in result
        assert result['rejectionReason'] == body.get('reason')
        assert (result['applied']['revision'] if result['applied'] else None) == revision
    async with isolated_db() as db:
        updated = await db.get_one(Proposal, proposal.id)
        assert updated.state == final_state
        decision = await db.get(ProposalDecision, proposal.id)
        assert (decision is not None) == (final_state != 'pending')
        log = await db.scalar(select(Audit).where(Audit.request_id == UUID(response.headers['x-request-id'])))
        if event is None:
            assert log is None
            assert not await db.scalar(select(RequestReplay.proposal_id))
        else:
            assert log and (log.event, log.source, log.subject_type, log.subject_id, log.outcome) == (
                event,
                'web',
                'proposal',
                proposal.id,
                'success',
            )
            assert (log.project_id, log.actor_id, log.reason_code, log.details) == (
                project_actors.project,
                project_actors.writer,
                None,
                {'actorRole': 'user', 'projectName': 'Proposal project'},
            )
            assert await db.scalar(select(RequestReplay.proposal_id)) == proposal.id
        model = catalog_model.TestCase if entity == 'tc' else catalog_model.Tool
        catalog = (await db.scalars(select(model).where(model.project_id == project_actors.project))).all()
        expected = 1 if head is not None or (operation == 'create' and revision) or condition == 'name_taken' else 0
        assert len(catalog) == expected
        if catalog:
            assert catalog[0].head_revision == (revision or head or 1)


async def _restrict(db: AsyncSession, actors: ProjectActors, state: str, token: str) -> None:
    if state in ('reader', 'lost_write', 'project_manager_only'):
        db.add(AccountPermission(account_id=actors.writer, code='console.qa.write', effect='deny'))
        if state == 'project_manager_only':
            db.add_all([
                AccountPermission(account_id=actors.writer, code='console.qa.read', effect='deny'),
                AccountPermission(account_id=actors.writer, code='console.project.manage', effect='allow'),
            ])
    elif state == 'outside':
        await db.execute(delete(AccountProject).where(AccountProject.account_id == actors.writer))
    elif state in ('expired', 'restricted'):
        actor = await sessions.authenticate(db, token)
        session = await db.get_one(WebSession, actor.session.id)
        if state == 'expired':
            session.expires_at = sessions.now_utc()
        else:
            account = await db.get_one(Account, actors.writer)
            account.must_change_password = True
            account.temporary_password_expires_at = sessions.now_utc() + timedelta(hours=1)
            session.scope = 'password_change'


@pytest.mark.parametrize(('access', 'action', 'status', 'code'), _CONTRACT['access'])
async def test_proposal_access(
    project_actors: ProjectActors,
    isolated_db: async_sessionmaker[AsyncSession],
    access: str,
    action: str,
    status: int,
    code: str | None,
) -> None:
    """Protect listing, detail, decision and eligibility for each request condition."""
    headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'first-decision'}
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors, review=access == 'not_recipient')
        await _restrict(db, project_actors, access, headers['Cookie'].partition('=')[2])
    if access == 'wrong_origin':
        headers['Origin'] = 'https://other.example.org'
    elif access == 'wrong_tab':
        headers['X-QA-User'] = str(project_actors.author)
    elif access in ('author_key', 'device'):
        headers.pop('Cookie')
        headers['Authorization'] = f'Bearer {access}-fixture'
    elif access == 'no_key':
        headers.pop('Idempotency-Key')
    proposal_id = uuid4() if access == 'missing' else proposal.id
    async with client_for_console() as client:
        if action == 'list':
            response = await client.get(f'{API}/projects/{project_actors.project}/proposals', headers=headers)
        elif action == 'detail':
            response = await client.get(f'{API}/proposals/{proposal_id}', headers=headers)
        else:
            response = await client.post(_decision_path(proposal_id), headers=headers, json={'decision': 'approve'})
    if code is not None:
        assert_contract_error(response, status, code)
        async with isolated_db() as db:
            assert (await db.get_one(Proposal, proposal.id)).state == 'pending'
    else:
        assert response.status_code == status
        result = response.json()
        if action != 'decide':
            entry = result['items'][0] if action == 'list' else result
            assert entry['canDecide'] is False
            assert (entry['submitterKind'], entry['originRoundId']) == ('author_agent', None)
            assert 'decidedAt' not in entry
            assert 'decidedByEmail' not in entry


@pytest.mark.parametrize(('first', 'saved', 'access', 'again', 'status', 'outcome'), _CONTRACT['replays'])
async def test_decision_replay(
    project_actors: ProjectActors,
    isolated_db: async_sessionmaker[AsyncSession],
    first: dict[str, str],
    saved: dict,
    access: str,
    again: dict[str, str],
    status: int,
    outcome: dict | str,
) -> None:
    """Replay the persisted decision, reauthorize it and preserve the originally applied revision."""
    expected_revision = saved['applied']['revision'] if saved['applied'] is not None else None
    async with isolated_db.begin() as db:
        if expected_revision == 4:
            proposal = await _seed_proposal(db, project_actors, 'tool', 'update', 3, 3)
        else:
            proposal = await _seed_proposal(db, project_actors)
    headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'decision-replay'}
    path = _decision_path(proposal.id)
    async with client_for_console() as client:
        initial = await client.post(path, headers=headers, json=first)
        assert initial.status_code == 200
        detail = initial.json()
        assert 'decidedByEmail' not in detail
        assert detail['state'] == saved['state']
        if detail['applied']:
            assert detail['applied']['revision'] == expected_revision
        async with isolated_db.begin() as db:
            await _restrict(db, project_actors, access, headers['Cookie'].partition('=')[2])
        repeated = await client.post(path, headers=headers, json=again)
    if isinstance(outcome, str):
        assert_contract_error(repeated, status, outcome)
    else:
        assert repeated.status_code == status and repeated.json() == detail
        assert 'decidedByEmail' not in repeated.json()
    async with isolated_db() as db:
        assert (await db.scalars(select(ProposalDecision.proposal_id))).one() == proposal.id
        assert (await db.scalars(select(Audit.event).where(Audit.subject_type == 'proposal'))).one() == (
            'proposal_approved' if saved['state'] == 'approved' else 'proposal_rejected'
        )


async def test_decided_proposals_show_current_decider_email_and_query_once(
    project_actors: ProjectActors,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Return current decider emails on decided reads, batch the lookup and omit it elsewhere."""
    async with isolated_db.begin() as db:
        first = await _seed_proposal(db, project_actors, 'tc')
        second = await _seed_proposal(db, project_actors, 'tool', proposal_key='P-2')
        third = await _seed_proposal(db, project_actors, 'tc', proposal_key='P-3')
        pending = await _seed_proposal(db, project_actors, 'tc', proposal_key='P-4')
    writer_headers = await issue_session_headers(isolated_db, project_actors.writer) | {
        'Idempotency-Key': 'writer-first'
    }
    admin_headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'admin-third'}
    list_path = f'{API}/projects/{project_actors.project}/proposals'
    async with client_for_console() as client:
        approved = await client.post(_decision_path(first.id), headers=writer_headers, json={'decision': 'approve'})
        assert approved.status_code == 200 and 'decidedByEmail' not in approved.json()
        one_statements, one_page = await _read_with_statements(client, f'{list_path}?tab=decided', admin_headers)
        (one_item,) = one_page['items']
        assert one_item['proposalId'] == str(first.id)
        assert one_item['decidedByEmail'] == 'decider@example.org'
        assert _email_queries(one_statements) == 1

        rejected = await client.post(
            _decision_path(second.id),
            headers=writer_headers | {'Idempotency-Key': 'writer-second'},
            json={'decision': 'reject', 'reason': '중복'},
        )
        assert rejected.status_code == 200 and 'decidedByEmail' not in rejected.json()
        repeated = await client.post(
            _decision_path(second.id),
            headers=writer_headers | {'Idempotency-Key': 'writer-second'},
            json={'decision': 'reject', 'reason': '중복'},
        )
        assert repeated.status_code == 200 and repeated.json() == rejected.json()
        assert 'decidedByEmail' not in repeated.json()
        owner_decision = await client.post(
            _decision_path(third.id), headers=admin_headers, json={'decision': 'approve'}
        )
        assert owner_decision.status_code == 200 and 'decidedByEmail' not in owner_decision.json()

        three_statements, three_page = await _read_with_statements(client, f'{list_path}?tab=decided', admin_headers)
        assert _email_queries(three_statements) == 1
        assert len(three_statements) == len(one_statements)
        assert {item['proposalId']: item['decidedByEmail'] for item in three_page['items']} == {
            str(first.id): 'decider@example.org',
            str(second.id): 'decider@example.org',
            str(third.id): 'owner@example.org',
        }
        pending_statements, pending_page = await _read_with_statements(
            client, f'{list_path}?tab=pending', admin_headers
        )
        assert _email_queries(pending_statements) == 0
        assert pending_page['items'] and all('decidedByEmail' not in item for item in pending_page['items'])

        detail = await client.get(f'{API}/proposals/{first.id}', headers=admin_headers)
        assert detail.status_code == 200 and detail.json()['decidedByEmail'] == 'decider@example.org'
        pending_detail = await client.get(f'{API}/proposals/{pending.id}', headers=admin_headers)
        assert pending_detail.status_code == 200 and 'decidedByEmail' not in pending_detail.json()

        async with isolated_db.begin() as db:
            writer = await db.get_one(Account, project_actors.writer)
            writer.email_norm = 'updated-decider@example.org'
            writer.status = 'disabled'
            owner = await db.get_one(Account, administrator)
            owner.email_norm = 'updated-owner@example.org'
        admin_headers = await issue_session_headers(isolated_db, administrator)
        updated_statements, updated_page = await _read_with_statements(
            client, f'{list_path}?tab=decided', admin_headers
        )
        assert _email_queries(updated_statements) == 1
        assert len(updated_statements) == len(one_statements)
        assert {item['proposalId']: item['decidedByEmail'] for item in updated_page['items']} == {
            str(first.id): 'updated-decider@example.org',
            str(second.id): 'updated-decider@example.org',
            str(third.id): 'updated-owner@example.org',
        }
        updated_detail = await client.get(f'{API}/proposals/{first.id}', headers=admin_headers)
        assert updated_detail.status_code == 200
        assert updated_detail.json()['decidedByEmail'] == 'updated-decider@example.org'


@pytest.mark.parametrize('entity', ['tc', 'tool'])
@pytest.mark.parametrize(('head', 'query', 'status', 'outcome'), _REV_ROWS)
async def test_catalog_detail_revision(
    project_actors: ProjectActors,
    isolated_db: async_sessionmaker[AsyncSession],
    entity: str,
    head: int,
    query: dict[str, int | float],
    status: int,
    outcome: int | str,
) -> None:
    """Read the specified immutable revision without exposing another project's objects."""
    async with isolated_db.begin() as db:
        item, _ = await _asset(db, project_actors, entity, head)
    collection = 'test-cases' if entity == 'tc' else 'tools'
    headers = await issue_session_headers(isolated_db, project_actors.writer)
    async with client_for_console() as client:
        response = await client.get(
            f'{API}/projects/{project_actors.project}/{collection}/{item}', params=query, headers=headers
        )
    if isinstance(outcome, str):
        assert_contract_error(response, status, outcome)
    else:
        assert response.status_code == status
        definition = response.json()
        assert definition['revision'] == outcome
        assert definition['outlineMarkdown' if entity == 'tc' else 'purpose'] == f'Baseline {outcome}'


async def test_decided_tab_orders_by_instant_and_filters_audit(
    project_actors: ProjectActors, administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Sort decision timestamps by instant across offsets and expose both decision audit filters."""
    async with isolated_db.begin() as db:
        first = await _seed_proposal(db, project_actors, 'tc')
        second = await _seed_proposal(db, project_actors, 'tool', proposal_key='P-2')
        first.submitted_at = second.submitted_at + timedelta(days=1)
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'scope-is-per-path'}
    async with client_for_console() as client:
        for row, payload in [(first, {'decision': 'approve'}), (second, {'decision': 'reject', 'reason': '중복'})]:
            response = await client.post(_decision_path(row.id), headers=headers, json=payload)
            assert response.status_code == 200
        async with isolated_db.begin() as db:
            (await db.get_one(ProposalDecision, first.id)).decided_at = datetime.fromisoformat(
                '2026-01-01T09:00:00+09:00'
            )
            (await db.get_one(ProposalDecision, second.id)).decided_at = datetime.fromisoformat('2026-01-01T02:00:00Z')
        path = f'{API}/projects/{project_actors.project}/proposals'
        page = await client.get(path, headers=headers, params={'tab': 'decided'})
        assert page.status_code == 200
        assert [item['proposalId'] for item in page.json()['items']] == [str(second.id), str(first.id)]
        page = await client.get(
            path, headers=headers, params={'tab': 'decided', 'entity': 'tc', 'submitterKind': 'author_agent'}
        )
        assert page.status_code == 200
        (item,) = page.json()['items']
        assert item['proposalId'] == str(first.id) and item['canDecide'] is False
        empty = await client.get(path, headers=headers, params={'tab': 'decided', 'submitterKind': 'review_agent'})
        assert empty.status_code == 200 and empty.json() == {'items': []}
        for event, id_ in [('proposal_approved', first.id), ('proposal_rejected', second.id)]:
            log = await client.get(f'{API}/audit-events', params={'event': event}, headers=headers)
            assert log.status_code == 200
            (entry,) = log.json()['items']
            assert (entry['event'], entry['subjectType'], entry['subjectId'], entry['projectId']) == (
                event,
                'proposal',
                str(id_),
                str(project_actors.project),
            )


async def test_detail_shows_distinct_current_and_base_snapshots(
    project_actors: ProjectActors, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Read the exact submitted revision and current revision along with the proposed replacement."""
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors, 'tool', 'update', 1, 3)
    headers = await issue_session_headers(isolated_db, project_actors.writer)
    async with client_for_console() as client:
        response = await client.get(f'{API}/proposals/{proposal.id}', headers=headers)
        assert response.status_code == 200
        detail = response.json()
        assert (detail['base']['revision'], detail['current']['revision']) == (1, 3)
        assert (detail['base']['purpose'], detail['current']['purpose']) == ('Baseline 1', 'Baseline 3')
        assert detail['replacement'] == _TOOL and detail['canDecide']


async def test_blank_usage_tool_reads_in_proposal_detail(
    project_actors: ProjectActors, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Expose stored blank Tool usage in proposal snapshots and replacement."""
    async with isolated_db.begin() as db:
        tool = await tools.create_tool(
            db,
            project_actors.project,
            tools.ToolContent(_TOOL['name'], _TOOL['purpose'], _TOOL['requiresBrowserSession'], ''),
            actor_id=project_actors.writer,
        )
        proposal = await _seed_proposal(
            db, project_actors, 'tool', 'update', 1, None, existing_target=(tool.id, tool.key)
        )
        proposal.replacement = _TOOL | {'bodyMarkdown': ''}
    headers = await issue_session_headers(isolated_db, project_actors.writer)
    async with client_for_console() as client:
        response = await client.get(f'{API}/proposals/{proposal.id}', headers=headers)
    assert response.status_code == 200
    detail = response.json()
    assert not detail['base']['bodyMarkdown']
    assert not detail['current']['bodyMarkdown']
    assert not detail['replacement']['bodyMarkdown']


async def test_pending_orders_by_submission_and_filters_target(
    project_actors: ProjectActors, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Order pending proposals by submission and filter out proposals targeting a different TC."""
    async with isolated_db.begin() as db:
        latest = await _seed_proposal(db, project_actors, 'tc', 'update', 1, 1)
        oldest = await _seed_proposal(db, project_actors, 'tc', 'update', 1, 1, proposal_key='P-2')
        oldest.submitted_at = latest.submitted_at - timedelta(days=1)
        assert oldest.target_id is not None and oldest.target_key is not None
        middle = await _seed_proposal(
            db,
            project_actors,
            'tc',
            'update',
            1,
            proposal_key='P-3',
            existing_target=(oldest.target_id, oldest.target_key),
        )
        middle.submitted_at = oldest.submitted_at + timedelta(hours=1)
    headers = await issue_session_headers(isolated_db, project_actors.writer)
    path = f'{API}/projects/{project_actors.project}/proposals'
    async with client_for_console() as client:
        page = await client.get(path, headers=headers, params={'tab': 'pending'})
        targeted = await client.get(path, headers=headers, params={'targetId': str(oldest.target_id)})
    assert page.status_code == targeted.status_code == 200
    assert [row['proposalId'] for row in page.json()['items']] == [str(row.id) for row in (oldest, middle, latest)]
    assert [row['proposalId'] for row in targeted.json()['items']] == [str(oldest.id), str(middle.id)]


@pytest.mark.parametrize('key', ['', '   '], ids=['empty', 'whitespace'])
async def test_decision_requires_nonblank_idempotency_key(
    project_actors: ProjectActors, isolated_db: async_sessionmaker[AsyncSession], key: str
) -> None:
    """Reject an empty or whitespace-only key and leave the proposal pending."""
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors)
    headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': key}
    async with client_for_console() as client:
        response = await client.post(_decision_path(proposal.id), headers=headers, json={'decision': 'approve'})
    assert_contract_error(response, 422, 'INVALID_PAYLOAD')
    async with isolated_db() as db:
        assert (await db.get_one(Proposal, proposal.id)).state == 'pending'
        assert await db.get(ProposalDecision, proposal.id) is None
        assert await db.scalar(select(RequestReplay.proposal_id)) is None


@pytest.mark.parametrize(
    ('change', 'status', 'code'),
    [
        ('lost_write', 403, 'FORBIDDEN'),
        ('outside', 404, 'NOT_FOUND'),
        ('expired', 401, 'SESSION_EXPIRED'),
        ('restricted', 403, 'PASSWORD_CHANGE_REQUIRED'),
    ],
)
async def test_proposal_rechecks_session_and_authorization(
    project_actors: ProjectActors,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    status: int,
    code: str,
) -> None:
    """Apply a permission, scope or session change after the dependency authorizes the write."""
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors)
    headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'decision-check'}
    original = write_access.recheck_write_permission

    async def after_change(
        identity: sessions.SessionIdentity, db: AsyncSession, permission: str, *, admin: bool = False, lock: bool = True
    ) -> sessions.Principal:
        async with isolated_db.begin() as changes:
            await _restrict(changes, project_actors, change, headers['Cookie'].partition('=')[2])
        return await original(identity, db, permission, admin=admin, lock=lock)

    monkeypatch.setattr(write_access, 'recheck_write_permission', after_change)
    async with client_for_console() as client:
        response = await client.post(_decision_path(proposal.id), headers=headers, json={'decision': 'approve'})
    assert_contract_error(response, status, code)
    async with isolated_db() as db:
        assert (await db.get_one(Proposal, proposal.id)).state == 'pending'
        assert await db.get(ProposalDecision, proposal.id) is None


async def test_concurrent_approvals_have_one_winner(
    project_actors: ProjectActors,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overlap separate human requests at the proposal lock and record one decision and revision."""
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors)
    first = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'first-approve'}
    second = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'second-approve'}
    locked, competing = asyncio.Event(), asyncio.Event()
    apply = decisions._apply
    find = proposals_crud.find_proposal

    async def hold(db: AsyncSession, row: Proposal, actor_id: UUID) -> decisions.Applied:
        locked.set()
        await asyncio.wait_for(competing.wait(), timeout=5)
        return await apply(db, row, actor_id)

    async def wait_for_lock(
        db: AsyncSession, proposal_id: UUID, scope: list[UUID] | None, *, lock: bool
    ) -> Proposal | None:
        if lock and locked.is_set():
            competing.set()
        return await find(db, proposal_id, scope, lock=lock)

    monkeypatch.setattr(decisions, '_apply', hold)
    monkeypatch.setattr(proposals_crud, 'find_proposal', wait_for_lock)
    async with client_for_console() as client, asyncio.TaskGroup() as group:
        winner = group.create_task(
            client.post(_decision_path(proposal.id), headers=first, json={'decision': 'approve'})
        )
        await asyncio.wait_for(locked.wait(), timeout=5)
        loser = group.create_task(
            client.post(_decision_path(proposal.id), headers=second, json={'decision': 'approve'})
        )
    assert winner.result().status_code == 200
    assert_contract_error(loser.result(), 409, 'ALREADY_DECIDED')
    async with isolated_db() as db:
        assert (await db.scalars(select(catalog_model.TestCase.head_revision))).one() == 1
        assert (await db.scalars(select(ProposalDecision.actor_id))).one() == project_actors.writer
        assert (
            await db.scalars(select(Audit.event).where(Audit.subject_type == 'proposal'))
        ).one() == 'proposal_approved'


async def _wait_for_lock_waiter(db: AsyncSession, blocker: int) -> None:
    async with asyncio.timeout(5):
        while not await db.scalar(  # ruff:ignore[async-busy-wait] - Poll the PostgreSQL lock catalog.
            text('SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted AND :blocker = ANY(pg_blocking_pids(pid)))'),
            {'blocker': blocker},
        ):
            await asyncio.sleep(0.01)


async def test_decision_holds_actor_lock_until_commit(
    project_actors: ProjectActors, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Serialize a decision with deactivation and reject later decisions from that session."""
    async with isolated_db.begin() as db:
        first = await _seed_proposal(db, project_actors)
        second = await _seed_proposal(db, project_actors, proposal_key='P-2')
    headers = await issue_session_headers(isolated_db, project_actors.writer)
    decide = decisions.decide
    locked: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    release = asyncio.Event()

    async def hold_after_authorization(
        db: AsyncSession, *args, **kwargs
    ) -> tuple[decisions.DecisionReceipt, decisions.RenamedCase | None]:
        # Pause before proposal writes or foreign-key checks acquire their own locks.
        blocker = await db.scalar(text('SELECT pg_backend_pid()'))
        assert isinstance(blocker, int)
        locked.set_result(blocker)
        await release.wait()
        return await decide(db, *args, **kwargs)

    async def deactivate() -> None:
        async with isolated_db.begin() as db:
            (await db.get_one(Account, project_actors.writer)).status = 'disabled'

    monkeypatch.setattr(decisions, 'decide', hold_after_authorization)
    async with client_for_console() as client:
        async with asyncio.TaskGroup() as group:
            approval = group.create_task(
                client.post(
                    _decision_path(first.id),
                    headers=headers | {'Idempotency-Key': 'before-deactivation'},
                    json={'decision': 'approve'},
                )
            )
            try:
                blocker = await asyncio.wait_for(locked, timeout=5)
                group.create_task(deactivate())
                async with isolated_db() as observer:
                    await _wait_for_lock_waiter(observer, blocker)
            finally:
                release.set()
        assert approval.result().status_code == 200
        later = await client.post(
            _decision_path(second.id),
            headers=headers | {'Idempotency-Key': 'after-deactivation'},
            json={'decision': 'approve'},
        )
    assert_contract_error(later, 401, 'SESSION_EXPIRED')
    async with isolated_db() as db:
        assert (await db.get_one(Proposal, first.id)).state == 'approved'
        assert (await db.get_one(Proposal, second.id)).state == 'pending'
        assert (await db.get_one(ProposalDecision, first.id)).actor_id == project_actors.writer
        assert await db.get(ProposalDecision, second.id) is None


async def test_concurrent_updates_of_same_tc_recheck_base_after_project_lock(
    project_actors: ProjectActors,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serialize approvals for two proposals on the same TC before either applies its change."""
    async with isolated_db.begin() as db:
        first = await _seed_proposal(db, project_actors, 'tc', 'update', 1, 1)
        assert first.target_id is not None and first.target_key is not None
        second = await _seed_proposal(
            db,
            project_actors,
            'tc',
            'update',
            1,
            proposal_key='P-2',
            existing_target=(first.target_id, first.target_key),
        )
        second.replacement = _CASE | {'name': 'Alternative TC update'}
    first_headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'first'}
    second_headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'second'}
    apply = decisions._apply
    locked: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    release = asyncio.Event()

    async def pause_first(db: AsyncSession, row: Proposal, actor_id: UUID) -> decisions.Applied:
        if row.id == first.id:
            pid = await db.scalar(text('SELECT pg_backend_pid()'))
            assert isinstance(pid, int)
            locked.set_result(pid)
            await release.wait()
        return await apply(db, row, actor_id)

    monkeypatch.setattr(decisions, '_apply', pause_first)
    async with client_for_console() as client, asyncio.TaskGroup() as group:
        winner = group.create_task(
            client.post(_decision_path(first.id), headers=first_headers, json={'decision': 'approve'})
        )
        try:
            blocker = await asyncio.wait_for(locked, timeout=5)
            async with isolated_db() as probe:
                # A foreign-key check can hold KEY SHARE. Only the project write lock conflicts here.
                with pytest.raises(DBAPIError) as lock_error:
                    await probe.scalar(
                        select(catalog_model.Project.id)
                        .where(catalog_model.Project.id == project_actors.project)
                        .with_for_update(read=True, key_share=True, nowait=True)
                    )
                assert getattr(lock_error.value.orig, 'sqlstate', None) == '55P03'
            loser = group.create_task(
                client.post(_decision_path(second.id), headers=second_headers, json={'decision': 'approve'})
            )
            async with isolated_db() as observer:
                await _wait_for_lock_waiter(observer, blocker)
        finally:
            release.set()
    assert winner.result().status_code == 200
    assert_contract_error(loser.result(), 409, 'STALE_REVISION')
    async with isolated_db() as db:
        assert (await db.get_one(catalog_model.TestCase, first.target_id)).head_revision == 2
        assert (await db.scalars(select(ProposalDecision.proposal_id))).one() == first.id
        assert (await db.get_one(Proposal, second.id)).state == 'pending'


async def test_approval_can_commit_while_submitter_revokes_key(
    project_actors: ProjectActors,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Let a distinct human decide an already submitted proposal while the author key is revoked."""
    author = await issue_session_headers(isolated_db, project_actors.author)
    decider = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'approve-after-revoke'}
    apply = decisions._apply
    locked, revoked = asyncio.Event(), asyncio.Event()

    async def hold(db: AsyncSession, row: Proposal, actor_id: UUID) -> decisions.Applied:
        locked.set()
        await asyncio.wait_for(revoked.wait(), timeout=5)
        return await apply(db, row, actor_id)

    monkeypatch.setattr(decisions, '_apply', hold)
    async with client_for_console() as client:
        issued = await client.post(f'{API}/me/author-key', headers=author)
        assert issued.status_code == 201
        secret = {'Authorization': f'Bearer {issued.json()["secret"]}', 'Idempotency-Key': 'submit-before-revoke'}
        body = {
            'project_id': str(project_actors.project),
            'entity': 'tc',
            'operation': 'create',
            'replacement': _CASE,
            'reason': '제안',
        }
        submitted = await client.post('/api/v1/author/tools/proposal_submit', headers=secret, json=body)
        assert submitted.status_code == 200
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(
                client.post(
                    _decision_path(UUID(submitted.json()['proposal_id'])), headers=decider, json={'decision': 'approve'}
                )
            )
            await asyncio.wait_for(locked.wait(), timeout=5)
            removed = await client.request(
                'DELETE', f'{API}/me/author-key', headers=author, json={'keyId': issued.json()['keyId']}
            )
            assert removed.status_code == 204
            revoked.set()
        assert pending.result().status_code == 200
        repeat = await client.post('/api/v1/author/tools/proposal_submit', headers=secret, json=body)
    assert_contract_error(repeat, 401, 'INVALID_CREDENTIALS')


async def test_decision_dependency_rejects_denied_writer(
    project_actors: ProjectActors, isolated_db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse a denied writer before the write use case runs its own checks."""
    async with isolated_db.begin() as db:
        proposal = await _seed_proposal(db, project_actors)
        db.add(AccountPermission(account_id=project_actors.writer, code='console.qa.write', effect='deny'))
    use_case = AsyncMock(side_effect=AssertionError('The dependency must stop this request'))
    monkeypatch.setattr(console_proposals, 'decide_proposal', use_case)
    headers = await issue_session_headers(isolated_db, project_actors.writer) | {'Idempotency-Key': 'decision-check'}
    async with client_for_console() as client:
        response = await client.post(_decision_path(proposal.id), headers=headers, json={'decision': 'approve'})
    assert_contract_error(response, 403, 'FORBIDDEN')
    use_case.assert_not_awaited()
