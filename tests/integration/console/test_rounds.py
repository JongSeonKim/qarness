import asyncio

from uuid import UUID, uuid4

import pytest

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.catalog.model.projects import SutTarget
from backend.app.catalog.service import projects, test_cases
from backend.app.execution.model.rounds import Round, RoundAssignee, RoundCase
from backend.app.user.model import Account, AccountPermission, AccountProject
from backend.app.user.service import add_human
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]
BODY = {'sutVersion': 'v1', 'tcIds': [], 'sutUrls': {'web': 'https://example.org'}}


@pytest.fixture
async def project(isolated_db: Factory, administrator: UUID) -> UUID:
    """Install an empty project with one versioned target."""
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='QA')
        db.add(
            SutTarget(
                project_id=project.id,
                name='web',
                url='https://example.org',
                kind='account',
                test_account_ref=uuid4(),
                test_account_name='private',
            )
        )
        return project.id


async def test_create_and_read(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Read live labels and emails while replay preserves the initial membership and frozen targets."""
    path = f'{API}/projects/{project}'
    async with isolated_db.begin() as db:
        user = await add_human(db, email='one@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=user, project_id=project))
        other = await projects.create_project(db, key='ZZ', name='Other')
        content = test_cases.CaseContent(
            'Login', 'Intro', False, (test_cases.Step('Open', 'Body'),), (), category='Auth'
        )
        tc = await test_cases.create_case(db, project, content, actor_id=administrator)
        foreign = await test_cases.create_case(db, other.id, content, actor_id=administrator)
        ref = (await db.get_one(SutTarget, (project, 'web'))).test_account_ref
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'same'}
    second = await issue_session_headers(isolated_db, user)
    body = BODY | {'name': 'Alpha', 'assigneeIds': [str(user)], 'tcIds': [str(tc.id)]}
    async with client_for_console() as client:
        options = await client.get(path + '/round-options', headers=headers)
        assert options.json()['canWriteRounds'] is True
        assert options.json()['cases'] == [{'tcId': str(tc.id), 'tcKey': tc.key, 'name': 'Login', 'category': 'Auth'}]
        assert 'private' not in options.text and str(ref) not in options.text
        assert {x['userId'] for x in options.json()['assigneeCandidates']} == {str(user), str(administrator)}
        for change in [{'tcIds': [str(tc.id), str(foreign.id)]}, {'assigneeIds': [str(user), str(uuid4())]}]:
            assert_contract_error(
                await client.post(path + '/rounds', headers=headers, json=body | change), 404, 'NOT_FOUND'
            )
        for change in [
            {'assigneeIds': []},
            {'assigneeIds': None},
            {'name': None},
            {'sutUrls': None},
            {'profiles': {}},
            {'canWriteRounds': True},
            {'testAccountRef': 'secret'},
            {'sutUrls': {'web': 'http://user@host'}},
            {'sutVersion': ' '},
            {'defaultsRevision': 0},
        ]:
            assert_contract_error(
                await client.post(path + '/rounds', headers=headers, json=body | change), 422, 'INVALID_PAYLOAD'
            )
        created = await client.post(path + '/rounds', headers=headers, json=body)
        assert created.status_code == 201
        key = created.json()['roundId']
        assert created.json()['roundNo'] == 1
        for project_id in (project, other.id):
            with pytest.raises(IntegrityError):
                async with isolated_db.begin() as db:
                    db.add(RoundCase(id=uuid4(), project_id=project_id, round_id=UUID(key), tc_id=foreign.id))
        assert created.json()['assignees'] == [{'userId': str(user), 'email': 'one@example.org'}]
        assert_contract_error(await client.post(path + '/rounds', headers=headers, json=BODY), 409, 'REQUEST_CHANGED')
        assert_contract_error(
            await client.post(f'{API}/projects/{other.id}/rounds', headers=headers, json=body), 409, 'REQUEST_CHANGED'
        )
        lookup = f'{API}/me/requests/same'
        assert_contract_error(await client.get(lookup, headers=second), 404, 'NOT_FOUND')
        async with isolated_db.begin() as db:
            (await db.get_one(Account, user)).email_norm = 'new@example.org'
            await db.execute(delete(SutTarget))
        for response in [
            await client.get(lookup, headers=headers),
            await client.post(path + '/rounds', headers=headers, json=body),
        ]:
            assert response.json() == created.json() | {
                'assignees': [{'userId': str(user), 'email': 'new@example.org'}]
            }
        listing = await client.get(
            path + '/execution-view', params={'screen': 'S4', 'search': ' alP '}, headers=headers
        )
        assert listing.headers['cache-control'] == 'no-store'
        (row,) = listing.json()['rounds']
        assert 'cases' not in row and row['tcCount'] == 1 and row['assigneeVersion'] == 1
        params = {'screen': 'S6', 'roundId': key}
        detail = await client.get(path + '/execution-view', params=params, headers=headers)
        assert detail.json()['canWriteRounds'] is True
        assert detail.json()['rounds'] == [row | {'cases': [{'tcId': str(tc.id), 'tcKey': tc.key, 'name': 'Login'}]}]
        assert_contract_error(
            await client.get(f'{API}/projects/{other.id}/execution-view', params=params, headers=headers),
            404,
            'NOT_FOUND',
        )
        async with isolated_db.begin() as db:
            assert (await db.get_one(Round, UUID(key))).account_snapshot_ref == {'web': str(ref)}
            db.add(AccountPermission(account_id=administrator, code='console.qa.write', effect='deny'))
        assert_contract_error(await client.get(lookup, headers=headers), 404, 'NOT_FOUND')
        assert_contract_error(await client.post(path + '/rounds', headers=headers, json=body), 403, 'SCOPE_DENIED')
        assert (await client.get(path + '/round-options', headers=headers)).json()['canWriteRounds'] is False
        empty = await client.get(path + '/execution-view?screen=S4&search=missing', headers=headers)
        assert empty.json() == {'screen': 'S4', 'rounds': [], 'canWriteRounds': False}


async def test_concurrent_rounds(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Serialize duplicate requests and distinct writers with independent accounts at the same project."""
    async with isolated_db.begin() as db:
        other = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other, project_id=project))
    a = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'one'}
    b = await issue_session_headers(isolated_db, other) | {'Idempotency-Key': 'one'}
    async with client_for_console() as client, asyncio.timeout(10):
        barrier = asyncio.Barrier(3)

        async def send(headers: dict[str, str]) -> dict:
            await barrier.wait()
            response = await client.post(f'{API}/projects/{project}/rounds', headers=headers, json=BODY)
            assert response.status_code == 201
            return response.json()

        first, again, second = await asyncio.gather(send(a), send(a), send(b))
        assert first == again and {first['roundNo'], second['roundNo']} == {1, 2}
        assert first['assignees'][0]['userId'] == str(administrator)
    async with isolated_db() as db:
        assert list(await db.scalars(text("select seq from change where scope='project' order by seq"))) == [1, 2]
        assert set(await db.scalars(text("select id from change where scope='self' and seq=version"))) == {
            administrator,
            other,
        }
        assert await db.scalar(text("select count(*) from audit where event='round_assignees_changed'")) == 2
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            await db.execute(delete(RoundAssignee).where(RoundAssignee.user_id == administrator))
            await db.flush()
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            await db.execute(update(Round).values(sut_version='changed'))


@pytest.mark.fresh_db
@pytest.mark.parametrize('table', ['audit', 'change'])
async def test_creation_rollback(project: UUID, administrator: UUID, isolated_db: Factory, table: str) -> None:
    """A failed audit or signal rolls back every effect including the replay receipt."""
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'fault'}
    async with isolated_db.begin() as db:
        content = test_cases.CaseContent('Login', 'Intro', False, (test_cases.Step('Open', 'Body'),), ())
        tc = await test_cases.create_case(db, project, content, actor_id=administrator)
        await db.execute(text(f'ALTER TABLE {table} ADD CONSTRAINT reject_creation CHECK(false) NOT VALID'))
    async with client_for_console() as client:
        try:
            response = await client.post(
                f'{API}/projects/{project}/rounds', headers=headers, json=BODY | {'tcIds': [str(tc.id)]}
            )
        except DBAPIError:
            pass
        else:
            assert response.status_code >= 500
    async with isolated_db() as db:
        for relation in ['qa_round', 'round_case', 'round_assignee', 'stream_head', 'change', 'request_replay']:
            assert not await db.scalar(text(f'select count(*) from {relation}'))
        assert not await db.scalar(text("select count(*) from audit where subject_type='round'"))


async def test_defaults_race(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Wait for an in-flight defaults edit before checking its revision or copying an account."""
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'race'}
    path = f'{API}/projects/{project}/rounds'
    body = {'defaultsRevision': 0, 'tcIds': [], 'sutVersion': 'v1'}
    async with client_for_console() as client, asyncio.timeout(10):
        async with isolated_db.begin() as db:
            pid = await db.scalar(text('select pg_backend_pid()'))
            await db.execute(text('update project set sut_targets_version=1 where id=:id'), {'id': project})
            await db.execute(
                update(SutTarget).where(SutTarget.project_id == project).values(url='https://example.org/')
            )
            pending = asyncio.create_task(client.post(path, headers=headers, json=body))
            while not await db.scalar(
                text('select exists(select from pg_locks where not granted and :pid=any(pg_blocking_pids(pid)))'),
                {'pid': pid},
            ):
                assert not pending.done()
                await asyncio.sleep(0.01)
        assert_contract_error(await pending, 409, 'DEFAULTS_CHANGED')
        created = await client.post(path, headers=headers, json=body | {'defaultsRevision': 1})
        assert created.json()['roundNo'] == 1
        direct = await client.post(path, headers=headers | {'Idempotency-Key': 'direct'}, json=BODY)
        assert direct.json()['roundNo'] == 2
        async with isolated_db() as db:
            first, second = await db.scalars(select(Round).order_by(Round.no))
            assert first.account_snapshot_ref and not second.account_snapshot_ref


async def test_shared_assignment(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """An explicit team omits the author and keeps only active readers within this project."""
    async with isolated_db.begin() as db:
        users = [
            await add_human(db, email=f'qa{i}@example.org', hashed_password='fixture', role='user') for i in range(5)
        ]
        db.add_all(AccountProject(account_id=user, project_id=project) for user in users[:-1])
        db.add(AccountPermission(account_id=users[2], code='console.qa.read', effect='deny'))
        (await db.get_one(Account, users[3])).status = 'disabled'
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'team'}
    path = f'{API}/projects/{project}'
    async with client_for_console() as client:
        outsider = await issue_session_headers(isolated_db, users[-1])
        assert_contract_error(await client.get(path + '/round-options', headers=outsider), 404, 'NOT_FOUND')
        options = await client.get(path + '/round-options', headers=headers)
        assert {row['userId'] for row in options.json()['assigneeCandidates']} == {
            str(user) for user in [administrator, *users[:2]]
        }
        for invalid in users[2:]:
            rejected = await client.post(
                path + '/rounds', headers=headers, json=BODY | {'assigneeIds': [str(invalid), str(users[0])]}
            )
            assert_contract_error(rejected, 404, 'NOT_FOUND')
            assert str(invalid) not in rejected.text
        selected = sorted(str(value) for value in users[:2])
        result = await client.post(path + '/rounds', headers=headers, json=BODY | {'assigneeIds': selected[::-1]})
        assert [person['userId'] for person in result.json()['assignees']] == selected
        key = result.json()['roundId']
        params = {'roundId': key, 'screen': 'S6'}
        assert_contract_error(
            await client.get(path + '/execution-view', headers=outsider, params=params), 404, 'NOT_FOUND'
        )
        detail = await client.get(path + '/execution-view', headers=headers, params=params)
        (entry,) = detail.json()['rounds']
        assert entry['tcCount'] == 0 and entry['cases'] == [] and entry['version'] == 1
        assert entry['lastActivityAt'] == entry['createdAt']
        async with isolated_db() as db:
            assert (
                sorted(
                    str(x) for x in await db.scalars(text("select entity_id from change where type='inbox.changed'"))
                )
                == selected
            )
            assert await db.scalar(text("select metadata->'after' from audit where subject_type='round'")) == selected


async def test_assignment_locks_candidate(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Recheck the nominated reader after a concurrent deactivation commits."""
    async with isolated_db.begin() as db:
        reader = await add_human(db, email='reader@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=reader, project_id=project))
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'nominate'}
    async with client_for_console() as client, asyncio.timeout(10):
        async with isolated_db.begin() as db:
            pid = await db.scalar(text('select pg_backend_pid()'))
            # A non-key update does not block the FK check. The service must lock the reader itself.
            await db.execute(update(Account).where(Account.id == reader).values(status='disabled'))
            pending = asyncio.create_task(
                client.post(
                    f'{API}/projects/{project}/rounds', headers=headers, json=BODY | {'assigneeIds': [str(reader)]}
                )
            )
            while not await db.scalar(
                text('select exists(select from pg_locks where not granted and :pid=any(pg_blocking_pids(pid)))'),
                {'pid': pid},
            ):
                assert not pending.done()
                await asyncio.sleep(0.01)
        assert_contract_error(await pending, 404, 'NOT_FOUND')
    async with isolated_db() as db:
        assert await db.scalar(select(Round.id)) is None


async def test_project_access_loss_blocks_replay(project: UUID, isolated_db: Factory) -> None:
    """Removing the original project assignment blocks both replay paths, even for a different requested project."""
    async with isolated_db.begin() as db:
        writer = await add_human(db, email='writer@example.org', hashed_password='fixture', role='user')
        other = await projects.create_project(db, key='XX', name='Other')
        db.add_all(AccountProject(account_id=writer, project_id=key) for key in [project, other.id])
    headers = await issue_session_headers(isolated_db, writer) | {'Idempotency-Key': 'lost'}
    async with client_for_console() as client:
        path = f'{API}/projects/{project}/rounds'
        assert (await client.post(path, headers=headers, json=BODY)).status_code == 201
        async with isolated_db.begin() as db:
            await db.execute(
                delete(AccountProject).where(AccountProject.account_id == writer, AccountProject.project_id == project)
            )
        assert_contract_error(await client.get(f'{API}/me/requests/lost', headers=headers), 404, 'NOT_FOUND')
        for key in [project, other.id]:
            assert_contract_error(
                await client.post(f'{API}/projects/{key}/rounds', headers=headers, json=BODY), 404, 'NOT_FOUND'
            )


async def test_list_order_and_literal_search(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Match literal wildcards and order both search and unfiltered results newest number first."""
    headers = await issue_session_headers(isolated_db, administrator)
    path = f'{API}/projects/{project}'
    async with client_for_console() as client:
        for name in ['A_B', 'A%B', 'A%_B', 'AxB']:
            response = await client.post(
                path + '/rounds', headers=headers | {'Idempotency-Key': str(uuid4())}, json=BODY | {'name': name}
            )
            assert response.status_code == 201
        for search, expected in [('', [4, 3, 2, 1]), ('%', [3, 2]), ('_', [3, 1]), ('  a% ', [3, 2]), ('2', [2])]:
            response = await client.get(
                path + '/execution-view', headers=headers, params={'screen': 'S4', 'search': search}
            )
            assert [row['roundNo'] for row in response.json()['rounds']] == expected


async def test_round_reads_require_permission(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Project access alone cannot expose round options, the list or a known round."""
    headers = await issue_session_headers(isolated_db, administrator)
    path = f'{API}/projects/{project}'
    async with client_for_console() as client:
        response = await client.post(path + '/rounds', headers=headers | {'Idempotency-Key': 'read'}, json=BODY)
        key = response.json()['roundId']
        async with isolated_db.begin() as db:
            db.add(AccountPermission(account_id=administrator, code='console.qa.read', effect='deny'))
        for route in ['round-options', 'execution-view?screen=S4', f'execution-view?screen=S6&roundId={key}']:
            assert_contract_error(await client.get(f'{path}/{route}', headers=headers), 403, 'SCOPE_DENIED')
