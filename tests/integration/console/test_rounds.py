import asyncio

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.catalog.model.projects import SutTarget
from backend.app.catalog.service import categories, projects, test_cases
from backend.app.execution.model.rounds import Round, RoundAssignee, RoundCase, RoundProfile
from backend.app.execution.service import rounds
from backend.app.user.model import Account, AccountPermission, AccountProject
from backend.app.user.model.accounts import WebSession
from backend.app.user.service import accounts, add_human
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers
from tests.support.project_locks import until_blocked_by

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import httpx

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]
BODY = {'sutVersion': 'v1', 'tcIds': [], 'sutUrls': {'web': 'https://example.org'}}
_CHOICES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/run_requests.yaml').read_text(encoding='utf-8')
)['round_choice']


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
        category = await categories.create_category(db, project, 'Auth')
        content = test_cases.CaseContent(
            'Login', 'Intro', False, (test_cases.Step('Open', 'Body'),), (), category_ids=(category.id,)
        )
        tc = await test_cases.create_case(db, project, content, actor_id=administrator)
        foreign = await test_cases.create_case(db, other.id, replace(content, category_ids=()), actor_id=administrator)
        ref = (await db.get_one(SutTarget, (project, 'web'))).test_account_ref
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'same'}
    second = await issue_session_headers(isolated_db, user)
    body = BODY | {'name': 'Alpha', 'assigneeIds': [str(user)], 'tcIds': [str(tc.id)]}
    async with client_for_console() as client:
        options = await client.get(path + '/round-options', headers=headers)
        assert options.json()['canWriteRounds'] is True
        assert options.json()['categories'] == [{'id': str(category.id), 'name': 'Auth'}]
        assert options.json()['cases'] == [
            {'tcId': str(tc.id), 'tcKey': tc.key, 'name': 'Login', 'categoryIds': [str(category.id)]}
        ]
        assert 'private' not in options.text and str(ref) not in options.text
        assert options.json()['accountTargets'] == ['web']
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
            {'profiles': None},
            {'profiles': {'tc': {'profileId': str(uuid4())}}},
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
        case = {'tcId': str(tc.id), 'tcKey': tc.key, 'name': 'Login', 'attempts': []}
        assert detail.json()['rounds'] == [
            row | {'cases': [case], 'myProfiles': {'tc': None, 'review': None}, 'accountTargets': ['web']}
        ]
        assert_contract_error(
            await client.get(f'{API}/projects/{other.id}/execution-view', params=params, headers=headers),
            404,
            'NOT_FOUND',
        )
        async with isolated_db.begin() as db:
            mine = await db.get_one(Round, UUID(key))
            columns = {column.key: getattr(mine, column.key) for column in Round.__table__.columns}
            for no in (1, 2):
                copy = Round(**columns | {'id': uuid4(), 'project_id': other.id, 'no': no})
                db.add(copy)
                await db.flush()
                db.add(
                    RoundAssignee(
                        round_id=copy.id, user_id=user, assigned_at=copy.created_at, assigned_by=administrator
                    )
                )
        numbered = await client.get(path + '/execution-view?screen=S6&roundNo=1', headers=headers)
        assert numbered.json() == detail.json()
        # The second number is missing here, though another project has it.
        assert_contract_error(
            await client.get(path + '/execution-view?screen=S6&roundNo=2', headers=headers), 404, 'NOT_FOUND'
        )
        async with isolated_db.begin() as db:
            assert (await db.get_one(Round, UUID(key))).account_snapshot_ref == {'web': str(ref)}
            db.add(AccountPermission(account_id=administrator, code='console.qa.write', effect='deny'))
        assert_contract_error(await client.get(lookup, headers=headers), 404, 'NOT_FOUND')
        assert_contract_error(await client.post(path + '/rounds', headers=headers, json=body), 403, 'FORBIDDEN')
        assert (await client.get(path + '/round-options', headers=headers)).json()['canWriteRounds'] is False
        empty = await client.get(path + '/execution-view?screen=S4&search=missing', headers=headers)
        assert empty.json() | {'cursor': None} == {
            'screen': 'S4',
            'rounds': [],
            'canWriteRounds': False,
            'cursor': None,
            'projectSeq': 1,
            'selfSeq': 0,
        }


async def test_profile_selection(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Keep only usable references of the creator, without a PC, and show them to nobody else."""
    async with isolated_db.begin() as db:
        other = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other, project_id=project))
        builtins = {item.kind: item.profile_id for item in await accounts.list_profiles(db, administrator)}
        await accounts.update_profile(
            db, administrator, builtins['review_default'], provider='codex', model='alpha', effort=None
        )
        added = {}
        for owner, name in [(administrator, 'mine'), (administrator, 'removed'), (other, 'theirs')]:
            added[name] = await accounts.add_profile(
                db, owner, name=name, provider='codex', model='alpha', effort=None, memo=''
            )
        await accounts.archive_profile(db, administrator, added['removed'], now=datetime.now(UTC))

    path = f'{API}/projects/{project}'
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:

        async def create(key: str, profiles: dict | None = None) -> httpx.Response:
            body = BODY if profiles is None else BODY | {'profiles': profiles}
            return await client.post(f'{path}/rounds', headers=headers | {'Idempotency-Key': key}, json=body)

        review = str(builtins['review_default'])
        mine = str(added['mine'])
        for refused in [
            {'tc': str(uuid4())},
            {'tc': str(added['removed'])},
            {'tc': str(added['theirs'])},
            {'tc': str(builtins['tc_default'])},
            {'review': review},
            {'tc': mine, 'review': review},
        ]:
            assert_contract_error(await create('rejected', refused), 409, 'PROFILE_UNAVAILABLE')
        async with isolated_db() as db:
            assert not await db.scalar(text('select count(*) from qa_round'))
        unchosen = {'tc': None, 'review': None}
        for key, profiles in [
            ('omitted', None),
            ('null', {'tc': None}),
            ('both', {'tc': mine, 'review': mine}),
        ]:
            created = await create(key, profiles)
            assert created.status_code == 201
            expected = unchosen | (profiles or {})
            assert created.json()['myProfiles'] == expected
            params = {'screen': 'S6', 'roundId': created.json()['roundId']}
            for viewer, seen in [(administrator, expected), (other, unchosen)]:
                detail = await client.get(
                    f'{path}/execution-view', params=params, headers=await issue_session_headers(isolated_db, viewer)
                )
                assert detail.json()['rounds'][0]['myProfiles'] == seen
            replayed = await client.get(f'{API}/me/requests/{key}', headers=headers)
            assert replayed.json() == created.json()
        listing = await client.get(f'{path}/execution-view', params={'screen': 'S4'}, headers=headers)
        assert not any('myProfiles' in item for item in listing.json()['rounds'])


@dataclass
class Chooser:
    """A writer of the project who neither created the round nor is assigned to it, and their profiles."""

    client: httpx.AsyncClient
    sessions: Factory
    user_id: UUID
    headers: dict[str, str]
    round_id: str
    profiles: dict[str, str]

    async def choose(self, role: str, profile: str | None, *, key: str | None = None) -> httpx.Response:
        return await self.client.put(
            f'{API}/rounds/{self.round_id}/my-profiles/{role}',
            json={'profileId': profile},
            headers=self.headers | {'Idempotency-Key': key or str(uuid4())},
        )

    async def rows(self) -> set[tuple[UUID, str, str]]:
        async with self.sessions() as db:
            return {(row.owner_id, row.role, str(row.profile_id)) for row in await db.scalars(select(RoundProfile))}

    async def footprint(self) -> tuple[object, ...]:
        """What a change to the round itself would move."""
        async with self.sessions() as db:
            row = await db.get_one(Round, UUID(self.round_id))
            return (
                row.version,
                row.last_activity_at,
                await db.scalar(text('select count(*) from change')),
                await db.scalar(text('select count(*) from audit')),
            )


@pytest.fixture
async def chooser(project: UUID, administrator: UUID, isolated_db: Factory) -> AsyncGenerator[Chooser]:
    """A round of the administrator, seen by another person who may write."""
    async with isolated_db.begin() as db:
        user = await add_human(db, email='writer@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=user, project_id=project))
        profiles = {}
        for name, owner in [('custom', user), ('kept', user), ('archived', user), ('foreign', administrator)]:
            profiles[name] = str(
                await accounts.add_profile(db, owner, name=name, provider='codex', model='alpha', effort=None, memo='')
            )
        await accounts.archive_profile(db, user, UUID(profiles['archived']), now=datetime.now(UTC))
        for item in await accounts.list_profiles(db, user):
            if item.kind != 'custom':
                profiles[item.kind] = str(item.profile_id)
    profiles['missing'] = str(uuid4())
    async with client_for_console() as client:
        created = await client.post(
            f'{API}/projects/{project}/rounds',
            headers=await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'round'},
            json=BODY,
        )
        assert created.status_code == 201, created.text
        headers = await issue_session_headers(isolated_db, user)
        yield Chooser(client, isolated_db, user, headers, created.json()['roundId'], profiles)


@pytest.mark.parametrize(('value', 'faults', 'outcome'), _CHOICES)
async def test_round_choice(chooser: Chooser, value: str | None, faults: list[str], outcome: str) -> None:
    """Store only one's own live added profile, without changing anything about the round itself."""
    role = 'review' if value == 'review_default' else 'tc'
    assert (await chooser.choose(role, chooser.profiles['kept'])).status_code == 200
    fault = next((name for name in faults if name != 'round_finalized'), None)
    profile = None if value is None else chooser.profiles[fault or value]
    if 'round_finalized' in faults:
        async with chooser.sessions.begin() as db:
            await db.execute(update(Round).values(status='finalized'))
    before = await chooser.footprint()

    response = await chooser.choose(role, profile, key='choice')

    looked_up = await chooser.client.get(f'{API}/me/requests/choice', headers=chooser.headers)
    assert await chooser.footprint() == before
    if outcome in ('saved', 'cleared'):
        answer = {'roundId': chooser.round_id, 'role': role, 'profileId': profile}
        assert (response.status_code, response.json()) == (200, answer)
        assert looked_up.json() == answer
        assert await chooser.rows() == ({(chooser.user_id, role, profile)} if profile else set())
    else:
        assert_contract_error(response, 409, outcome)
        assert_contract_error(looked_up, 404, 'NOT_FOUND')
        assert await chooser.rows() == {(chooser.user_id, role, chooser.profiles['kept'])}


async def test_a_late_resend_does_not_undo_a_newer_choice(chooser: Chooser, project: UUID) -> None:
    """Each role is kept on its own, the last write wins, and a key answers only the request it was used for."""
    first, second = chooser.profiles['custom'], chooser.profiles['kept']
    answered = await chooser.choose('tc', first, key='first')
    review = await chooser.choose('review', first, key='review')
    assert review.status_code == 200
    assert (await chooser.choose('tc', second)).status_code == 200

    resent = await chooser.choose('tc', first, key='first')

    assert (resent.status_code, resent.json()) == (200, answered.json())
    resent_review = await chooser.choose('review', first, key='review')
    looked_up = await chooser.client.get(f'{API}/me/requests/review', headers=chooser.headers)
    assert (resent_review.status_code, resent_review.json()) == (200, review.json())
    assert (looked_up.status_code, looked_up.json()) == (200, review.json())
    assert await chooser.rows() == {(chooser.user_id, 'tc', second), (chooser.user_id, 'review', first)}
    for role, profile in [('tc', second), ('review', first)]:
        assert_contract_error(await chooser.choose(role, profile, key='first'), 409, 'REQUEST_CHANGED')
    view = await chooser.client.get(
        f'{API}/projects/{project}/execution-view',
        params={'screen': 'S6', 'roundId': chooser.round_id},
        headers=chooser.headers,
    )
    assert view.json()['rounds'][0]['myProfiles'] == {'tc': second, 'review': first}


@pytest.mark.parametrize(('loss', 'status', 'code'), [('write', 403, 'FORBIDDEN'), ('project', 404, 'NOT_FOUND')])
async def test_choosing_requires_write_access(chooser: Chooser, loss: str, status: int, code: str) -> None:
    """Without write access or the project, nothing is stored."""
    async with chooser.sessions.begin() as db:
        if loss == 'write':
            db.add(AccountPermission(account_id=chooser.user_id, code='console.qa.write', effect='deny'))
        else:
            await db.execute(delete(AccountProject).where(AccountProject.account_id == chooser.user_id))

    response = await chooser.choose('tc', chooser.profiles['custom'])

    assert_contract_error(response, status, code)
    assert await chooser.rows() == set()


async def test_only_the_two_roles_can_be_chosen(chooser: Chooser) -> None:
    """Any other role in the path is an invalid request."""
    assert_contract_error(await chooser.choose('judge', chooser.profiles['custom']), 422, 'INVALID_PAYLOAD')


async def test_round_writes_replay_under_any_spelling_of_the_path(
    project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """The same key and body are a resend even when the path writes the ID differently."""
    async with isolated_db.begin() as db:
        content = test_cases.CaseContent('Login', 'Intro', False, (test_cases.Step('Open', 'Body'),), ())
        tc = await test_cases.create_case(db, project, content, actor_id=administrator)
    headers = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:

        async def twice(method: str, paths: tuple[str, str], key: str, body: dict) -> dict:
            first, again = [
                await client.request(method, path, headers=headers | {'Idempotency-Key': key}, json=body)
                for path in paths
            ]
            assert first.is_success, first.text
            assert (again.status_code, again.json()) == (first.status_code, first.json())
            return first.json()

        projects_path = (f'{API}/projects/{project}/rounds', f'{API}/projects/{project.hex.upper()}/rounds')
        created = await twice('POST', projects_path, 'create', BODY)
        key = UUID(created['roundId'])
        written, respelled = f'{API}/rounds/{key}', f'{API}/rounds/{key.hex.upper()}'
        await twice('POST', (f'{written}/cases', f'{respelled}/cases'), 'add', {'tcIds': [str(tc.id)]})
        team = {'assigneeIds': [str(administrator)], 'expectedAssigneeVersion': 1}
        await twice('PUT', (f'{written}/assignees', f'{respelled}/assignees'), 'team', team)


@pytest.mark.fresh_db
async def test_profile_removal_race(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """A creation that waits for a profile removal is judged against what that write committed."""
    async with isolated_db.begin() as db:
        profile = await accounts.add_profile(
            db, administrator, name='mine', provider='codex', model='alpha', effort=None, memo=''
        )
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'edit'}
    body = BODY | {'profiles': {'tc': str(profile)}}
    async with client_for_console() as client, asyncio.timeout(10):
        async with isolated_db.begin() as db:
            await accounts.lock_accounts(db, [administrator])
            await accounts.archive_profile(db, administrator, profile, now=datetime.now(UTC))
            pending = asyncio.create_task(client.post(f'{API}/projects/{project}/rounds', headers=headers, json=body))
            waiting = (
                "select count(*) from pg_stat_activity where datname=current_database() and wait_event_type='Lock'"
            )
            async with isolated_db() as watcher:
                while not await watcher.scalar(text(waiting)):
                    await asyncio.sleep(0.02)
                    await watcher.rollback()
        assert_contract_error(await pending, 409, 'PROFILE_UNAVAILABLE')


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
            assert_contract_error(await client.get(f'{path}/{route}', headers=headers), 403, 'FORBIDDEN')


@pytest.mark.parametrize('writing', [False, True])
async def test_permission_change_during_request(
    project: UUID, administrator: UUID, isolated_db: Factory, *, writing: bool
) -> None:
    """Keep an in-flight screen consistent, but recheck a write after the account lock."""
    headers = await issue_session_headers(isolated_db, administrator) | {'Idempotency-Key': 'permission'}
    path = f'{API}/projects/{project}'
    listing = f'{path}/execution-view?screen=S4'
    async with client_for_console() as client, asyncio.timeout(15):
        async with isolated_db.begin() as db:
            pid = await db.scalar(text('SELECT pg_backend_pid()'))
            await accounts.lock_accounts(db, [administrator])
            if writing:
                pending = asyncio.create_task(client.post(f'{path}/rounds', headers=headers, json=BODY))
            else:
                await db.execute(text('LOCK TABLE qa_round IN ACCESS EXCLUSIVE MODE'))
                pending = asyncio.create_task(client.get(listing, headers=headers))
            await until_blocked_by(isolated_db, pid, pending)
            db.add(AccountPermission(account_id=administrator, code='console.qa.write', effect='deny'))
        if writing:
            assert_contract_error(await pending, 403, 'FORBIDDEN')
        else:
            assert (await pending).json()['canWriteRounds'] is True
        current = await client.get(listing, headers=headers)
        assert current.json()['canWriteRounds'] is False
        assert current.json()['rounds'] == []


async def test_detail_writes(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Preserve the original response across concurrent adds and later membership changes."""
    async with isolated_db.begin() as db:
        user = await add_human(db, email='member@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=user, project_id=project))
        other = await projects.create_project(db, key='ZZ', name='Other')
        content = test_cases.CaseContent('Login', 'Intro', False, (test_cases.Step('Open', 'Body'),), ())
        first = await test_cases.create_case(db, project, content, actor_id=administrator)
        local = await test_cases.create_case(db, project, content, actor_id=administrator)
        foreign = await test_cases.create_case(db, other.id, content, actor_id=administrator)
    admin = await issue_session_headers(isolated_db, administrator)
    member = await issue_session_headers(isolated_db, user)
    async with client_for_console() as client, asyncio.timeout(10):
        created = await client.post(
            f'{API}/projects/{project}/rounds',
            headers=admin | {'Idempotency-Key': 'start'},
            json=BODY | {'tcIds': [str(first.id)]},
        )
        key = created.json()['roundId']
        path = f'{API}/rounds/{key}'
        headers = admin | {'Idempotency-Key': 'add'}
        body = {'tcIds': [str(local.id), str(first.id)]}
        assert_contract_error(
            await client.post(path + '/cases', headers=headers, json={'tcIds': [str(local.id), str(foreign.id)]}),
            404,
            'NOT_FOUND',
        )
        both = await asyncio.gather(*(client.post(path + '/cases', headers=headers, json=body) for _ in range(2)))
        assert [r.json() for r in both] == [{'added': [str(local.id)], 'existing': [str(first.id)]}] * 2
        assert (await client.get(f'{API}/me/requests/add', headers=admin)).json() == both[0].json()
        assert_contract_error(
            await client.post(path + '/cases', headers=headers, json={'tcIds': [str(foreign.id)]}),
            409,
            'REQUEST_CHANGED',
        )
        assert (await client.post(path + '/cases', headers=admin | {'Idempotency-Key': 'again'}, json=body)).json() == {
            'added': [],
            'existing': body['tcIds'],
        }
        headers = admin | {'Idempotency-Key': 'team'}
        team = {'assigneeIds': [str(user)], 'expectedAssigneeVersion': 1}
        for ids in [[], [str(user)] * 2, [str(uuid4())]]:
            missing = len(ids) == 1
            assert_contract_error(
                await client.put(path + '/assignees', headers=headers, json=team | {'assigneeIds': ids}),
                404 if missing else 422,
                'NOT_FOUND' if missing else 'INVALID_PAYLOAD',
            )
        saved = await asyncio.gather(*(client.put(path + '/assignees', headers=headers, json=team) for _ in range(2)))
        assert saved[0].json() == saved[1].json()
        assert saved[0].json()['version'] == 3
        assert_contract_error(await client.get(f'{API}/me/requests/team', headers=member), 404, 'NOT_FOUND')
        assert_contract_error(
            await client.put(path + '/assignees', headers=headers, json=team | {'expectedAssigneeVersion': 2}),
            409,
            'REQUEST_CHANGED',
        )
        headers = admin | {'Idempotency-Key': 'noop'}
        assert_contract_error(
            await client.put(path + '/assignees', headers=headers, json=team), 409, 'ASSIGNEES_CHANGED'
        )
        assert (
            await client.put(path + '/assignees', headers=headers, json=team | {'expectedAssigneeVersion': 2})
        ).json() == saved[0].json()
        assert (
            await client.put(
                f'{API}/users/{user}/projects',
                headers=admin,
                json={'expectedProjectIds': [str(project)], 'projectIds': []},
            )
        ).is_success
        view = await client.get(f'{API}/projects/{project}/execution-view?screen=S6&roundId={key}', headers=admin)
        current = view.json()['rounds'][0]
        assert current['assigneeReplacement'] == 'access_lost'
        assert current['assignees'] == created.json()['assignees']
        assert current['version'] == 4
        assert (await client.get(f'{API}/me/requests/team', headers=admin)).json() == saved[0].json()


@pytest.mark.parametrize('loss', ['role', 'projects', 'disabled', 'finalized'])
async def test_replace_race(project: UUID, administrator: UUID, isolated_db: Factory, loss: str) -> None:
    """Queue a nomination behind the round lock, then race a real access change."""
    admin = await issue_session_headers(isolated_db, administrator)
    async with isolated_db.begin() as db:
        user = await add_human(
            db, email='candidate@example.org', hashed_password='fixture', role='admin' if loss == 'role' else 'user'
        )
        if loss != 'role':
            db.add(AccountProject(account_id=user, project_id=project))
    if loss == 'disabled':
        await issue_session_headers(isolated_db, user)
    async with client_for_console() as client, asyncio.timeout(12):
        created = await client.post(
            f'{API}/projects/{project}/rounds', headers=admin | {'Idempotency-Key': 'start'}, json=BODY
        )
        key = UUID(created.json()['roundId'])
        async with isolated_db.begin() as db:
            pid = await db.scalar(text('select pg_backend_pid()'))
            await db.scalar(select(Round.id).where(Round.id == key).with_for_update())
            pending = asyncio.create_task(
                client.put(
                    f'{API}/rounds/{key}/assignees',
                    headers=admin | {'Idempotency-Key': 'edit'},
                    json={'assigneeIds': [str(user)], 'expectedAssigneeVersion': 1},
                )
            )
            while not await db.scalar(
                text('select exists(select from pg_locks where not granted and :pid=any(pg_blocking_pids(pid)))'),
                {'pid': pid},
            ):
                assert not pending.done()
                await asyncio.sleep(0.01)
            # The waiting replacement must already hold the candidate account.
            assert (
                await db.scalar(select(Account.id).where(Account.id == user).with_for_update(skip_locked=True)) is None
            )
            if loss == 'finalized':
                await db.execute(update(Round).where(Round.id == key).values(status='finalized'))
            elif loss == 'disabled':
                disable = asyncio.create_task(
                    client.post(f'{API}/users/{user}/disable', headers=admin, json={'expectedVersion': 1})
                )
            else:
                change = asyncio.create_task(
                    client.put(
                        f'{API}/users/{user}/{loss}',
                        headers=admin,
                        json={'role': 'user'}
                        if loss == 'role'
                        else {'expectedProjectIds': [str(project)], 'projectIds': []},
                    )
                )
        result = await pending
        if loss == 'finalized':
            assert_contract_error(result, 409, 'ROUND_FROZEN')
        else:
            assert result.status_code == 200
            if loss == 'disabled':
                assert (await disable).status_code == 204
            else:
                assert (await change).is_success
        async with isolated_db() as db:
            if loss == 'disabled':
                session = (await db.scalars(select(WebSession).where(WebSession.account_id == user))).one()
                assert session.revoked_at is not None
                assert (await db.get_one(Account, user)).session_epoch > session.epoch
            assert list(await db.scalars(select(RoundAssignee.user_id))) == [administrator]
            assert (await db.get_one(Round, key)).version == (1 if loss == 'finalized' else 3)


@pytest.mark.fresh_db
@pytest.mark.parametrize('failure', ['audit', 'change', 'no_candidate', 'none'])
async def test_bulk_loss(project: UUID, administrator: UUID, isolated_db: Factory, failure: str) -> None:
    """Deduplicate inbox recipients and roll back all rounds if one replacement cannot commit."""
    async with isolated_db.begin() as db:
        user = await add_human(db, email='sole@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=user, project_id=project))
    admin = await issue_session_headers(isolated_db, administrator)
    member = await issue_session_headers(isolated_db, user)
    async with client_for_console() as client:
        for i, h in enumerate([admin, admin, member]):
            result = await client.post(
                f'{API}/projects/{project}/rounds',
                headers=h | {'Idempotency-Key': str(i)},
                json=BODY | {'assigneeIds': [str(user)]},
            )
            assert result.status_code == 201
        async with isolated_db.begin() as db:
            if failure == 'no_candidate':
                db.add(AccountPermission(account_id=administrator, code='console.project.manage', effect='deny'))
            elif failure != 'none':
                await db.execute(text(f'ALTER TABLE {failure} ADD CONSTRAINT reject_loss CHECK(false) NOT VALID'))
        result = await client.put(
            f'{API}/users/{user}/projects', headers=admin, json={'expectedProjectIds': [str(project)], 'projectIds': []}
        )
        if failure == 'no_candidate':
            assert_contract_error(result, 409, 'ROUND_ASSIGNEE_REQUIRED')
        elif failure == 'none':
            assert result.is_success
        else:
            assert result.status_code >= 500
        async with isolated_db() as db:
            ok = failure == 'none'
            assert list(await db.scalars(select(RoundAssignee.user_id))) == [administrator if ok else user] * 3
            assert (
                bool(await db.scalar(select(AccountProject.account_id).where(AccountProject.account_id == user))) != ok
            )
            assert await db.scalar(text("select count(*) from change where type='round.changed'")) == (6 if ok else 3)
            assert await db.scalar(text("select count(*) from change where type='inbox.changed'")) == (5 if ok else 3)


async def test_loss_across_projects(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """Preserve finalized history and retained readers, and select the lowest eligible manager."""
    async with isolated_db.begin() as db:
        other = await projects.create_project(db, key='ZZ', name='Other')
        second = await add_human(db, email='second@example.org', hashed_password='fixture', role='admin')
        user = await add_human(db, email='round-owner@example.org', hashed_password='fixture', role='user')
        db.add_all(AccountProject(account_id=user, project_id=p) for p in (project, other.id))
    admin = await issue_session_headers(isolated_db, administrator)
    member = await issue_session_headers(isolated_db, user)
    async with client_for_console() as client:
        keys = []
        for i, (pid, users) in enumerate([
            (project, [user, second]),
            (other.id, [user]),
            (project, [user]),
            (project, [user]),
        ]):
            result = await client.post(
                f'{API}/projects/{pid}/rounds',
                headers=member | {'Idempotency-Key': str(i)},
                json=BODY | {'assigneeIds': [str(u) for u in users]},
            )
            keys.append(result.json()['roundId'])
        async with isolated_db.begin() as db:
            await db.execute(update(Round).where(Round.id == UUID(keys[-1])).values(status='finalized'))
        frozen = f'{API}/rounds/{keys[-1]}'
        assert_contract_error(
            await client.post(
                frozen + '/cases', headers=admin | {'Idempotency-Key': 'add'}, json={'tcIds': [str(uuid4())]}
            ),
            409,
            'ROUND_FROZEN',
        )
        assert (
            await client.put(
                f'{API}/users/{user}/projects',
                headers=admin,
                json={'expectedProjectIds': [str(project), str(other.id)], 'projectIds': []},
            )
        ).is_success
        for i, (pid, expected) in enumerate([
            (project, second),
            (other.id, min(second, administrator)),
            (project, min(second, administrator)),
            (project, user),
        ]):
            path = f'{API}/projects/{pid}/execution-view?screen=S6&roundId={keys[i]}'
            view = (await client.get(path, headers=admin)).json()['rounds'][0]
            assert [p['userId'] for p in view['assignees']] == [str(expected)]
            assert view.get('assigneeReplacement') == ('access_lost' if i in (1, 2) else None)
            assert view['version'] == (1 if i == 3 else 2)
            assert_contract_error(await client.get(path, headers=member), 404, 'NOT_FOUND')
        async with isolated_db() as db:
            assert await db.scalar(text("select count(*) from change where type='inbox.changed'")) == 7
            assert await db.scalar(text("select count(*) from change where type='round.changed'")) == 7


@pytest.mark.fresh_db
@pytest.mark.parametrize('table', ['audit', 'change'])
async def test_direct_change_failure(project: UUID, administrator: UUID, isolated_db: Factory, table: str) -> None:
    """The same key remains available after a failed assignment transaction."""
    async with isolated_db.begin() as db:
        reader = await add_human(db, email='reader@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=reader, project_id=project))
    admin = await issue_session_headers(isolated_db, administrator)
    headers = admin | {'Idempotency-Key': 'replace'}
    async with client_for_console() as client:
        result = await client.post(
            f'{API}/projects/{project}/rounds', headers=admin | {'Idempotency-Key': 'start'}, json=BODY
        )
        key = result.json()['roundId']
        path = f'{API}/rounds/{key}/assignees'
        async with isolated_db.begin() as db:
            await db.execute(text(f'ALTER TABLE {table} ADD CONSTRAINT reject_team CHECK(false) NOT VALID'))
        response = await client.put(
            path, headers=headers, json={'assigneeIds': [str(reader)], 'expectedAssigneeVersion': 1}
        )
        assert response.status_code >= 500
        assert_contract_error(await client.get(f'{API}/me/requests/replace', headers=admin), 404, 'NOT_FOUND')
        async with isolated_db.begin() as db:
            assert await db.scalar(select(Round.version)) == 1
            assert list(await db.scalars(select(RoundAssignee.user_id))) == [administrator]
            assert await db.scalar(text("select count(*) from audit where subject_type='round'")) == 1
            assert await db.scalar(text('select count(*) from change')) == 2
            await db.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT reject_team'))
        response = await client.put(
            path, headers=headers, json={'assigneeIds': [str(reader), str(administrator)], 'expectedAssigneeVersion': 1}
        )
        assert response.json()['assigneeVersion'] == 2


async def test_creator_precedes_manager(project: UUID, administrator: UUID, isolated_db: Factory) -> None:
    """An eligible creator takes priority over a manager with a lower ID."""
    async with isolated_db.begin() as db:
        other = await add_human(db, email='manager@example.org', hashed_password='fixture', role='admin')
        user = await add_human(db, email='sole@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=user, project_id=project))
    manager, creator = sorted((administrator, other))
    author = await issue_session_headers(isolated_db, creator)
    admin = await issue_session_headers(isolated_db, manager)
    async with client_for_console() as client:
        created = await client.post(
            f'{API}/projects/{project}/rounds',
            headers=author | {'Idempotency-Key': 'create'},
            json=BODY | {'assigneeIds': [str(user)]},
        )
        assert created.status_code == 201
        assert (
            await client.put(
                f'{API}/users/{user}/projects',
                headers=admin,
                json={'expectedProjectIds': [str(project)], 'projectIds': []},
            )
        ).is_success
    async with isolated_db() as db:
        assert list(await db.scalars(select(RoundAssignee.user_id))) == [creator]


@pytest.mark.parametrize('action', ['cases', 'assignees'])
async def test_detail_write_requires_permission(
    project: UUID, administrator: UUID, isolated_db: Factory, action: str
) -> None:
    """A reader may open the round but cannot add a valid case or replace its team."""
    async with isolated_db.begin() as db:
        user = await add_human(db, email='reader@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=user, project_id=project))
        db.add(AccountPermission(account_id=user, code='console.qa.write', effect='deny'))
        content = test_cases.CaseContent('Login', 'Intro', False, (test_cases.Step('Open', 'Body'),), ())
        tc = await test_cases.create_case(db, project, content, actor_id=administrator)
    admin = await issue_session_headers(isolated_db, administrator)
    reader = await issue_session_headers(isolated_db, user)
    async with client_for_console() as client:
        created = await client.post(
            f'{API}/projects/{project}/rounds', headers=admin | {'Idempotency-Key': 'create'}, json=BODY
        )
        key = created.json()['roundId']
        view = await client.get(f'{API}/projects/{project}/execution-view?screen=S6&roundId={key}', headers=reader)
        assert view.json()['canWriteRounds'] is False
        body = (
            {'tcIds': [str(tc.id)]} if action == 'cases' else {'assigneeIds': [str(user)], 'expectedAssigneeVersion': 1}
        )
        response = await client.request(
            'POST' if action == 'cases' else 'PUT',
            f'{API}/rounds/{key}/{action}',
            headers=reader | {'Idempotency-Key': 'write'},
            json=body,
        )
        assert_contract_error(response, 403, 'FORBIDDEN')
    async with isolated_db() as db:
        assert await db.scalar(select(Round.version)) == 1
        assert await db.scalar(select(RoundCase.id)) is None
        assert list(await db.scalars(select(RoundAssignee.user_id))) == [administrator]


async def test_loss_restarts_after_team_change(
    project: UUID, administrator: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Commit a new member after discovery and require a fresh transaction before removal."""
    async with isolated_db.begin() as db:
        target, other = [
            await add_human(db, email=f'member{i}@example.org', hashed_password='fixture', role='user')
            for i in range(2)
        ]
        db.add_all(AccountProject(account_id=u, project_id=project) for u in (target, other))
    admin = await issue_session_headers(isolated_db, administrator)
    original = rounds.participants
    attempts: list[int] = []
    async with client_for_console() as client, asyncio.timeout(10):
        created = await client.post(
            f'{API}/projects/{project}/rounds',
            headers=admin | {'Idempotency-Key': 'create'},
            json=BODY | {'assigneeIds': [str(target)]},
        )
        key = created.json()['roundId']

        async def discover(db: AsyncSession, user: UUID) -> list[tuple[UUID, UUID, UUID]]:
            members = await original(db, user)
            attempts.append((await db.execute(text('select txid_current()'))).scalar_one())
            if len(attempts) == 1:
                response = await client.put(
                    f'{API}/rounds/{key}/assignees',
                    headers=admin | {'Idempotency-Key': 'replace'},
                    json={'expectedAssigneeVersion': 1, 'assigneeIds': [str(target), str(other)]},
                )
                assert response.status_code == 200
            return members

        monkeypatch.setattr(rounds, 'participants', discover)
        assert (
            await client.put(
                f'{API}/users/{target}/projects',
                headers=admin,
                json={'expectedProjectIds': [str(project)], 'projectIds': []},
            )
        ).is_success
    assert len(attempts) == len(set(attempts)) == 2
    async with isolated_db() as db:
        assert list(await db.scalars(select(RoundAssignee.user_id))) == [other]
        assert await db.scalar(select(Round.assignee_version)) == 3
        assert (
            await db.scalar(
                text("select count(*) from audit where subject_type='round' and metadata->>'reason'='access_lost'")
            )
            == 1
        )
        assert await db.scalar(text("select count(*) from change where type='round.changed'")) == 3
        assert await db.scalar(text("select count(*) from change where type='inbox.changed'")) == 3
