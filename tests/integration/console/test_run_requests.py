"""Accept TC runs in batches against a real PC report and PostgreSQL."""

import asyncio

from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
import pytest
import yaml

from jsonschema import Draft202012Validator
from sqlalchemy import delete, func, select, text, update

from backend.app.catalog.model.projects import SutTarget
from backend.app.catalog.service import projects, test_cases, tools
from backend.app.console.model.changes import Change
from backend.app.console.service import run_requests
from backend.app.execution.domain import job_spec
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from backend.app.execution.service import rounds as execution_rounds
from backend.app.guide.model import EvidenceRule
from backend.app.guide.service import guides
from backend.app.review.service import provider_use as review_provider_use
from backend.app.system.model import RequestReplay
from backend.app.user.model import AccountProject, DaemonOwner, DaemonRegistration
from backend.app.user.service import accounts, add_human
from backend.app.user.service import daemon as user_daemon
from tests.integration.console.test_daemon_replacement import Owner
from tests.support.console_accounts import API, ORIGIN, assert_contract_error, issue_session_headers
from tests.support.daemon_pairing import START
from tests.support.daemon_person import Person, iso, login_expired, reported_provider, with_pc

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
    from datetime import datetime

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.fixtures.web import WorkerConsoleApp
    from tests.support.daemon_person import Edit

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures'
_TABLES = yaml.safe_load((_FIXTURES / 'contracts/run_requests.yaml').read_text(encoding='utf-8'))
_SWITCHES = yaml.safe_load((_FIXTURES / 'contracts/environment.yaml').read_text(encoding='utf-8'))
_CONTROL = yaml.safe_load((_FIXTURES / 'daemon/daemon-control.yaml').read_text(encoding='utf-8'))
_SUT = {'web': 'https://sut.example'}
_NEW_TOKEN = 'new-device-token'
# The two built-in profiles (A, B) and the added ones.
_PROFILES = {
    'A': ('claude', 'mock-exec', None),
    'B': ('codex', 'mock-review', 'high'),
    'C': ('claude', 'mock-exec', 'low'),
    'D': ('codex', 'mock-review', 'medium'),
    'E': ('claude', 'mock-exec', 'high'),
}


@dataclass
class World:
    """A connected person with profiles, cases and one round that holds the cases."""

    person: Person
    project_id: UUID
    round_id: str
    cases: list[UUID]
    profiles: dict[str, UUID]
    tool_id: UUID
    # What the person chose for the round, and the revision of each profile as their screen showed it.
    chosen: dict[str, str]
    revisions: dict[str, int]

    def item(self, tc: int = 0, *, expected: int = 0) -> dict[str, Any]:
        return {'tcId': str(self.cases[tc]), 'itemKey': str(uuid4()), 'expectedAttemptNo': expected}

    def ref(self, letter: str, revision: int | None = None) -> dict[str, Any]:
        return {'profileId': str(self.profiles[letter]), 'revision': revision or self.revisions[letter]}

    def seen(self) -> dict[str, Any]:
        """The profiles the confirmation shows; a built-in review without a model shows as null."""
        seen: dict[str, Any] = {'tc': self.ref(self.chosen.get('tc', 'A'))}
        review = self.chosen.get('review', 'B')
        if review in self.profiles:
            seen['review'] = self.ref(review) if review in self.revisions else None
        return seen

    async def send(
        self, items: list[dict[str, Any]], *, key: str = 'batch', seen: dict[str, Any] | None = None
    ) -> httpx.Response:
        return await self.person.client.post(
            f'{API}/rounds/{self.round_id}/runs',
            json={'expectedProfiles': self.seen() if seen is None else seen, 'items': items},
            headers=self.person.headers | {'Idempotency-Key': key},
        )

    async def choose(self, role: str, letter: str | None, *, key: str | None = None) -> None:
        response = await self.person.client.put(
            f'{API}/rounds/{self.round_id}/my-profiles/{role}',
            json={'profileId': str(self.profiles[letter]) if letter else None},
            headers=self.person.headers | {'Idempotency-Key': key or str(uuid4())},
        )
        assert response.status_code == 200, response.text

    async def lookup(self, key: str = 'batch', headers: dict[str, str] | None = None) -> httpx.Response:
        return await self.person.client.get(f'{API}/me/requests/{key}', headers=headers or self.person.headers)

    async def runs(self) -> list[tuple[UUID, int, str]]:
        async with self.person.sessions() as db:
            query = select(run_model.Run).order_by(run_model.Run.attempt, run_model.Run.id)
            return [(row.id, row.attempt, row.status) for row in await db.scalars(query)]

    async def round_state(self) -> tuple[int, list[str]]:
        """The round version and the project signals recorded so far."""
        async with self.person.sessions() as db:
            version = (await db.get_one(Round, UUID(self.round_id))).version
            signals = select(Change.type).where(Change.scope == 'project').order_by(Change.seq)
            return version, list(await db.scalars(signals))


@pytest.fixture
def app(worker_console_app: WorkerConsoleApp) -> Generator[FastAPI]:
    """Serve both the console and the PC endpoints from one borrowed app."""
    with worker_console_app.borrow() as borrowed:
        yield borrowed


@pytest.fixture
async def project(isolated_db: Factory, administrator: UUID) -> UUID:
    """A project whose target needs no test account."""
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='QA')
        db.add(SutTarget(project_id=project.id, name='web', url=_SUT['web'], kind='none'))
        return project.id


@pytest.fixture
async def person(
    app: FastAPI, isolated_db: Factory, administrator: UUID, clock: list[datetime]
) -> AsyncGenerator[Person]:
    """The administrator with one registered PC that has not connected yet."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        yield await with_pc(client, isolated_db, administrator, clock)


async def _set_builtin(db: AsyncSession, owner: UUID, kind: str, letter: str) -> UUID:
    profile_id = next(item.profile_id for item in await accounts.list_profiles(db, owner) if item.kind == kind)
    provider, model, effort = _PROFILES[letter]
    await accounts.update_profile(db, owner, profile_id, provider=provider, model=model, effort=effort)
    return profile_id


async def _save_again(db: AsyncSession, owner: UUID, profile_id: UUID, letter: str, revision: int) -> None:
    """Save the same value until the profile is at this revision."""
    provider, model, effort = _PROFILES[letter]
    profile = await accounts.find_profile(db, owner, profile_id)
    assert profile is not None
    for _ in range(profile.revision, revision):
        await accounts.update_profile(db, owner, profile_id, provider=provider, model=model, effort=effort)


async def _world(
    person: Person,
    project: UUID,
    *,
    case_count: int = 1,
    chosen: dict[str, str] | None = None,
    unset: tuple[str, ...] = (),
    revisions: dict[str, int] | None = None,
) -> World:
    """Build a round whose creator chose C and D unless told otherwise. ``unset`` leaves a built-in without a model."""
    owner = person.owner_id
    chosen = {'tc': 'C', 'review': 'D'} if chosen is None else chosen
    async with person.sessions.begin() as db:
        builtins = {item.kind: item.profile_id for item in await accounts.list_profiles(db, owner)}
        profiles = {'A': builtins['tc_default'], 'B': builtins['review_default']}
        for letter, kind in [('A', 'tc_default'), ('B', 'review_default')]:
            if letter not in unset:
                await _set_builtin(db, owner, kind, letter)
        for letter in 'CDE':
            provider, model, effort = _PROFILES[letter]
            profiles[letter] = await accounts.add_profile(
                db, owner, name=letter, provider=provider, model=model, effort=effort, memo=''
            )
        shown = {letter: 1 for letter in profiles if letter not in unset} | (revisions or {})
        for letter, revision in shown.items():
            await _save_again(db, owner, profiles[letter], letter, revision)
        tool = await tools.create_tool(
            db, project, tools.ToolContent('mail', 'Read mail', True, 'Open the inbox.'), actor_id=owner
        )
        cases = []
        for number in range(case_count):
            content = test_cases.CaseContent(
                f'Login {number}',
                'Sign in',
                False,
                (test_cases.Step('Open', 'The form is shown.'), test_cases.Step('Leave', '')),
                (tool.id,),
            )
            cases.append((await test_cases.create_case(db, project, content, actor_id=owner)).id)
    world = World(person, project, '', cases, profiles, tool.id, chosen, shown)
    body: dict[str, Any] = {'sutVersion': 'v1', 'sutUrls': _SUT, 'tcIds': [str(tc) for tc in cases]}
    body['profiles'] = {role: str(profiles[letter]) for role, letter in chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{project}/rounds', headers=person.headers | {'Idempotency-Key': 'round'}, json=body
    )
    assert created.status_code == 201, created.text
    world.round_id = created.json()['roundId']
    return world


def _states(response: httpx.Response) -> list[str]:
    return [item['state'] for item in response.json()['items']]


def _codes(response: httpx.Response) -> list[str | None]:
    return [item.get('error', {}).get('code') for item in response.json()['items']]


def _fail_items(monkeypatch: pytest.MonkeyPatch, tc_ids: set[UUID]) -> None:
    """Make the server fault while settling these TCs."""
    settle = run_requests._settle

    async def faulty(*args: Any) -> object:
        if args[4].tc_id in tc_ids:
            raise OSError('lost connection')
        return await settle(*args)

    monkeypatch.setattr(run_requests, '_settle', faulty)


def _silence(person: Person) -> None:
    """Long enough without a signal for the PC to count as offline."""
    person.clock[0] += timedelta(seconds=90)


async def _retire(db: AsyncSession, owner: UUID) -> None:
    await db.execute(
        update(DaemonRegistration)
        .where(DaemonRegistration.owner_id == owner, DaemonRegistration.retired_at.is_(None))
        .values(retired_at=START, retire_reason='disconnected')
    )


async def _replace_pc(db: AsyncSession, owner: UUID) -> None:
    await _retire(db, owner)
    (await db.get_one(DaemonOwner, owner)).last_epoch = 9
    db.add(
        DaemonRegistration(
            owner_id=owner,
            epoch=9,
            device_id='D9',
            device_name='New desk',
            os='macos',
            arch='arm64',
            approved_at=START,
            credential_hash=sha256(_NEW_TOKEN.encode()).digest(),
            credential_expires_at=START + timedelta(days=30),
        )
    )


@pytest.mark.fresh_db
async def test_an_accepted_run_keeps_what_it_was_accepted_with(
    person: Person, project: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Freeze the first definition for the round, and each attempt's profile and evidence criteria for itself."""
    await person.connect()
    world = await _world(person, project)
    owner = person.owner_id

    response = await world.send([item := world.item()])

    assert response.status_code == 202, response.text
    (result,) = response.json()['items']
    run_id = UUID(result['runId'])
    snapshot_of = {'kind': 'custom', 'revision': 1}
    assert result == {
        'tcId': item['tcId'],
        'itemKey': item['itemKey'],
        'state': 'accepted',
        'runId': str(run_id),
        'attemptNo': 1,
        'profiles': {
            role: snapshot_of
            | {
                'profileId': str(world.profiles[letter]),
                'name': letter,
                'provider': _PROFILES[letter][0],
                'requestedModel': _PROFILES[letter][1],
                'reasoningEffort': _PROFILES[letter][2],
            }
            for role, letter in [('tc', 'C'), ('review', 'D')]
        },
    }
    async with person.sessions() as db:
        run = await db.get_one(run_model.Run, run_id)
        job = await db.scalar(select(run_model.Job))
        steps = list(await db.scalars(select(run_model.RunStep).order_by(run_model.RunStep.step_id)))
    assert (run.status, run.version, run.requester_id, len(run.run_tag)) == ('waiting', 1, owner, 8)
    assert [(step.step_id, step.result, step.criteria_version) for step in steps] == [('1', None, 1), ('2', None, 1)]
    assert job is not None
    assert (job.run_id, job.role, job.state, job.queue_no, job.owner_id) == (run_id, 'tc', 'queued', 1, owner)
    spec: Any = job.spec
    Draft202012Validator({'$defs': _CONTROL['$defs'], '$ref': '#/$defs/JobSpec'}).validate(spec)
    Draft202012Validator({'$defs': _CONTROL['$defs'], '$ref': '#/$defs/ExecInput'}).validate(spec['input'])
    assert job.spec_fingerprint == job_spec.fingerprint(spec)
    assert (spec['requester_ref'], spec['provider'], spec['effort']) == (str(owner), 'claude_code', 'low')
    assert spec['config_version'] == f'{world.profiles["C"]}:1'
    assert spec['input']['sut'] == {'targets': _SUT, 'version': 'v1'}
    assert spec['input']['overview'] == 'Sign in'
    async with person.sessions() as db:
        _, criteria = await guides.evidence_rule(db)
        execution_guide = await guides.latest_guide(db, 'execution')
    assert spec['input']['instructions'] == job_spec.instructions(job_spec.Criteria(1, criteria))
    assert execution_guide is not None and execution_guide[1] not in spec['input']['instructions']
    assert [(step['step_id'], step['title'], step['body']) for step in spec['input']['steps']] == [
        ('1', 'Open', 'The form is shown.'),
        ('2', 'Leave', ''),
    ]
    assert spec['input']['tools'] == [
        {'name': 'mail', 'purpose': 'Read mail', 'needs_browser': True, 'body': 'Open the inbox.'}
    ]

    async with person.sessions.begin() as db:
        await tools.update_tool(
            db,
            project,
            world.tool_id,
            tools.ToolContent('mail', 'Changed', False, 'Changed'),
            expected_revision=1,
            actor_id=owner,
        )
        changed = test_cases.CaseContent('Changed', '', False, (test_cases.Step('Other', 'Other'),), ())
        await test_cases.update_case(db, project, world.cases[0], changed, expected_revision=1, actor_id=owner)
        await accounts.update_profile(db, owner, world.profiles['C'], provider='codex', model='mock-exec', effort=None)
        await db.execute(update(run_model.Run).values(status='aborted', ended_at=START))
        newer = '# 증거 기준 2\n'
        db.add(EvidenceRule(revision=2, body=newer, body_hash=sha256(newer.encode()).hexdigest()))
    # A new revision of the criteria is deployed together with the names it allows.
    monkeypatch.setitem(job_spec.EVIDENCE_KINDS, 2, ('state', 'response', 'presence', 'log'))
    again = world.item(expected=1)
    # The default effort is the one the PC reports when the run is accepted.
    response = await world.send([again], key='again', seen=world.seen() | {'tc': world.ref('C', 2)})

    assert response.status_code == 202, response.text
    (second,) = response.json()['items']
    assert (second['attemptNo'], second['profiles']['tc']['reasoningEffort']) == (2, 'medium')
    async with person.sessions() as db:
        first_job, second_job = await db.scalars(select(run_model.Job).order_by(run_model.Job.queue_no))
        assert len(list(await db.scalars(select(run_model.Snapshot)))) == 1
    assert (first_job.spec, first_job.spec_fingerprint) == (spec, job.spec_fingerprint)
    assert second_job.spec['input'] == spec['input'] | {
        'instructions': job_spec.instructions(job_spec.Criteria(2, newer))
    }
    async with person.sessions() as db:
        versions = await db.execute(select(run_model.RunStep.run_id, run_model.RunStep.criteria_version))
        assert {(run, version) for run, version in versions} == {(run_id, 1), (UUID(second['runId']), 2)}
    assert (second_job.queue_no, second_job.spec['provider']) == (2, 'codex')
    view = await person.client.get(
        f'{API}/projects/{project}/execution-view',
        params={'screen': 'S6', 'roundId': world.round_id},
        headers=person.headers,
    )
    attempts = view.json()['rounds'][0]['cases'][0]['attempts']
    assert [(item['runId'], item['attemptNo'], item['status'], item['stepTotal']) for item in attempts] == [
        (str(run_id), 1, 'aborted', 2),
        (second['runId'], 2, 'waiting', 2),
    ]


# How each fault of the table shows in a heartbeat. Each takes the body and the provider the profile uses.
_FAULTS: dict[str, Callable[[dict[str, Any], dict[str, Any]], object]] = {
    'role_unsupported': lambda _, provider: provider['roles'][0].update(ready=False, reason='unsupported'),
    'isolation_not_ready': lambda body, _: body['isolation'].update(ready=False, reason='work_dir_unavailable'),
    'isolation_unknown': lambda body, _: body.update(isolation_observed_at=iso(START - timedelta(seconds=60))),
    'provider_not_installed': lambda _, provider: provider.update(installed=False, version=None, models=[]),
    'model_unavailable': lambda _, provider: provider.update(models=[]),
    'effort_unsupported': lambda _, provider: [
        model.update(efforts=['xhigh'], default_effort='xhigh') for model in provider['models']
    ],
    'tc_unknown': lambda _, provider: provider.update(observed_at=iso(START - timedelta(seconds=60))),
    'slot': lambda body, _: body['capacity']['providers'][0].update(used=1),
}


def _block(fault: str, web: str) -> Edit:
    """Change the heartbeat so that this provider cannot take the profile."""

    def edit(body: dict[str, Any]) -> None:
        _FAULTS[fault](body, reported_provider(body, web))

    return edit


async def _apply(world: World, change: dict[str, Any]) -> None:
    """Change the profiles or the PC after the confirmation was opened."""
    person, owner = world.person, world.person.owner_id
    async with person.sessions.begin() as db:
        for letter, revision in change.get('revision', {}).items():
            await _save_again(db, owner, world.profiles[letter], letter, revision)
        for letter in change.get('archived', []):
            await accounts.archive_profile(db, owner, world.profiles[letter], now=START)
    for name, web, affected in [('tc_block', 'claude', 'tc'), ('review_block', 'codex', 'review')]:
        match change.get(name):
            case None:
                continue
            case 'provider_disabled':
                response = await person.switch(web, 0, enabled=False, acknowledgedDefaults=[affected])
                assert response.status_code == 204, response.text
            case 'login_required':
                await person.report(login_expired(web))
            case fault:
                await person.report(_block(fault, web))
    if fault := change.get('tc_wait'):
        await person.report(_block(fault, 'claude'))


async def _stored_batches(world: World) -> list[dict[str, Any]]:
    """The copies the recorded batch requests run with."""
    async with world.person.sessions() as db:
        results = await db.scalars(select(RequestReplay.result).where(RequestReplay.round_id.is_not(None)))
        return [result for result in results if result and 'generation' in result]


@pytest.mark.parametrize(('own', 'state', 'seen', 'outcome', 'frozen'), _TABLES['profile_selection'])
async def test_profile_selection(
    person: Person,
    project: UUID,
    own: dict[str, str],
    state: dict[str, Any],
    seen: dict[str, list[Any] | None],
    outcome: str,
    frozen: list[str | None] | None,
) -> None:
    """Run every TC with the round choice or the built-in, only if that is what the confirmation showed."""
    await person.connect()
    world = await _world(
        person,
        project,
        chosen=own,
        unset=tuple(state.get('unset', [])),
        revisions={
            letter: revision
            for letter, revision in {'A': 7, 'B': 4, 'C': 2, 'D': 3}.items()
            if letter not in state.get('unset', [])
        },
    )
    await _apply(world, state)

    response = await world.send(
        [world.item()], seen={role: world.ref(*ref) if ref else None for role, ref in seen.items()}
    )

    if frozen is None:
        assert_contract_error(response, 409, outcome)
        assert_contract_error(await world.lookup(), 404, 'NOT_FOUND')
        assert await _stored_batches(world) == []
        assert await world.runs() == []
        return
    letters = {str(profile): letter for letter, profile in world.profiles.items()}

    def named(copy: dict[str, Any] | None) -> str | None:
        return f'{letters[copy["profileId"]]}{copy["revision"]}' if copy else None

    (stored,) = await _stored_batches(world)
    assert [named(stored['profiles'][role]) for role in ('tc', 'review')] == frozen
    (result,) = response.json()['items']
    if outcome != 'accepted':
        assert response.status_code == 200, response.text
        assert (result['state'], result['error']['code'], result['error']['retryable']) == ('rejected', outcome, False)
        assert await world.runs() == []
        return
    assert response.status_code == 202, response.text
    assert [named(result['profiles'][role]) for role in ('tc', 'review')] == frozen


async def test_an_account_linked_round_queues_nothing(person: Person, project: UUID) -> None:
    """Refuse every item of a round that needs a test account."""
    async with person.sessions.begin() as db:
        await db.execute(update(SutTarget).values(kind='account', test_account_ref=uuid4(), test_account_name='qa'))
    await person.connect()
    world = await _world(person, project, case_count=2)

    response = await world.send([world.item(0), world.item(1)])

    assert (response.status_code, _codes(response)) == (200, ['SUT_ACCOUNT_UNSUPPORTED'] * 2)
    async with person.sessions() as db:
        for model in (run_model.Snapshot, run_model.Run, run_model.Job):
            assert await db.scalar(select(model)) is None


@pytest.mark.parametrize(('states', 'code'), _TABLES['batch_status'])
async def test_batch_status(
    person: Person, project: UUID, monkeypatch: pytest.MonkeyPatch, states: list[str], code: int
) -> None:
    """A rejected item is one that names an attempt which does not exist."""
    await person.connect()
    world = await _world(person, project, case_count=len(states))
    _fail_items(monkeypatch, {world.cases[i] for i, state in enumerate(states) if state == 'pending'})

    response = await world.send([world.item(i, expected=5 if s == 'rejected' else 0) for i, s in enumerate(states)])

    assert (response.status_code, _states(response)) == (code, states)
    looked_up = await world.lookup()
    assert (looked_up.status_code, looked_up.json()) == (200, response.json())


@pytest.mark.parametrize(('states', 'versions', 'signals'), _TABLES['batch_changes'])
async def test_only_accepted_items_change_the_round(
    person: Person,
    project: UUID,
    monkeypatch: pytest.MonkeyPatch,
    states: list[str],
    versions: int,
    signals: int,
) -> None:
    """Count one version and one pair of signals for each accepted item."""
    await person.connect()
    world = await _world(person, project, case_count=len(states))
    _fail_items(monkeypatch, {world.cases[i] for i, state in enumerate(states) if state == 'pending'})
    version, before = await world.round_state()

    response = await world.send([world.item(i, expected=5 if s == 'rejected' else 0) for i, s in enumerate(states)])

    assert _states(response) == states
    after_version, after = await world.round_state()
    assert after_version - version == versions
    assert after[len(before) :] == ['run.changed', 'round.changed'] * (signals // 2)


@pytest.mark.parametrize(('first', 'then', 'code'), _TABLES['batch_replay'])
async def test_a_resend_settles_only_what_is_pending(
    person: Person,
    project: UUID,
    monkeypatch: pytest.MonkeyPatch,
    first: list[str],
    then: list[str],
    code: int,
) -> None:
    """Use the copy recorded the first time, even after the round choice and the profiles changed."""
    await person.connect()
    world = await _world(person, project, case_count=len(first))
    items = [world.item(i, expected=5 if state == 'rejected' else 0) for i, state in enumerate(then)]
    pending = {world.cases[i] for i, state in enumerate(first) if state == 'pending'}
    # An item that ends up rejected after being pending is refused because the PC went silent meanwhile.
    silenced = any(a == 'pending' and b == 'rejected' for a, b in zip(first, then, strict=True))
    if silenced:
        for item, state in zip(items, first, strict=True):
            item['expectedAttemptNo'] = 0 if state == 'pending' else item['expectedAttemptNo']
    with monkeypatch.context() as fault:
        _fail_items(fault, pending)
        response = await world.send(items)
    assert _states(response) == first
    runs = await world.runs()

    if silenced:
        _silence(person)
    await world.choose('tc', 'E')
    async with person.sessions.begin() as db:
        await accounts.archive_profile(db, person.owner_id, world.profiles['C'], now=START)
    resent = await world.send(items)

    assert (resent.status_code, _states(resent)) == (code, then)
    assert len(await world.runs()) == then.count('accepted')
    assert set(runs) <= set(await world.runs())
    for item, state in zip(resent.json()['items'], then, strict=True):
        if state == 'accepted':
            assert item['profiles']['tc'] | world.ref('C') == item['profiles']['tc']
    assert (await world.lookup()).json() == resent.json()


async def test_a_request_key_answers_only_its_owner_and_its_body(person: Person, project: UUID) -> None:
    """Replay the same body, refuse a different one and hide the key from others."""
    await person.connect()
    world = await _world(person, project, case_count=2)
    item = world.item()
    first = await world.send([item])

    assert (await world.send([item])).json() == first.json()
    assert len(await world.runs()) == 1
    tc_only = {'tc': world.ref('C')}
    for items, seen in [
        ([item, world.item(1)], None),
        ([item], tc_only),
        ([item], tc_only | {'review': None}),
        ([world.item()], None),
    ]:
        assert_contract_error(await world.send(items, seen=seen), 409, 'REQUEST_CHANGED')
    async with person.sessions.begin() as db:
        other = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other, project_id=project))
    headers = await issue_session_headers(person.sessions, other)
    assert_contract_error(await world.lookup(headers=headers), 404, 'NOT_FOUND')
    assert_contract_error(await world.send([world.item() | {'tcId': str(uuid4())}], key='outside'), 404, 'NOT_FOUND')


@pytest.mark.parametrize(
    'respell', [pytest.param(lambda text: text.replace('-', ''), id='bare'), pytest.param(str.upper, id='upper')]
)
async def test_another_spelling_of_the_round_id_names_the_same_round(
    person: Person, project: UUID, respell: Callable[[str], str]
) -> None:
    """An item key stays taken, and a resend stays a resend, however the path writes the ID."""
    await person.connect()
    world = await _world(person, project, case_count=2)
    item = world.item()
    first = await world.send([item])
    written, world.round_id = world.round_id, respell(world.round_id)
    assert world.round_id != written

    reused = await world.send([world.item(1) | {'itemKey': item['itemKey']}], key='other')
    resent = await world.send([item])

    assert_contract_error(reused, 409, 'REQUEST_CHANGED')
    assert (resent.status_code, resent.json()) == (202, first.json())
    assert len(await world.runs()) == 1


async def test_a_number_too_large_to_store_is_refused_like_any_other(person: Person, project: UUID) -> None:
    """The contract bounds neither a profile revision nor an expected attempt number."""
    await person.connect()
    world = await _world(person, project, case_count=2)
    huge = 2**31

    changed = await world.send([world.item()], seen={'tc': world.ref('C', huge)})
    response = await world.send([world.item(0), world.item(1, expected=huge)])

    assert_contract_error(changed, 409, 'PROFILE_CHANGED')
    assert response.status_code == 202, response.text
    assert _codes(response) == [None, 'ATTEMPT_CHANGED']
    assert (await world.lookup()).json() == response.json()


async def _enter(person: Person, state: str) -> None:
    """Put the registration in force into this connection state."""
    silence = {'unconfirmed': 45, 'offline': 90}.get(state)
    if silence is not None:
        person.clock[0] += timedelta(seconds=silence)
        return
    async with person.sessions.begin() as db:
        current = update(DaemonRegistration).where(
            DaemonRegistration.owner_id == person.owner_id, DaemonRegistration.retired_at.is_(None)
        )
        match state:
            case 'reconnect_required':
                await db.execute(current.values(credential_expires_at=START - timedelta(seconds=1)))
            case 'update_required':
                await db.execute(current.values(update_reason='capability'))
            case 'disconnected':
                await _retire(db, person.owner_id)
            case 'none':
                await db.execute(delete(DaemonRegistration).where(DaemonRegistration.owner_id == person.owner_id))


@pytest.mark.parametrize(('saved', 'current', 'state', 'outcome'), _TABLES['batch_generation'])
async def test_a_pending_item_is_judged_by_the_pc_in_force(
    person: Person,
    project: UUID,
    monkeypatch: pytest.MonkeyPatch,
    saved: int | None,
    current: int | None,
    state: str,
    outcome: str,
) -> None:
    """The table's generations 3 and 4 stand for the PC at the first request and the one that replaced it."""
    await person.connect()
    world = await _world(person, project)
    if saved is None:
        await _enter(person, 'none')
    items = [world.item()]
    with monkeypatch.context() as fault:
        _fail_items(fault, set(world.cases))
        assert _states(await world.send(items)) == ['pending']

    if current is not None and current != saved:
        async with person.sessions.begin() as db:
            await _replace_pc(db, person.owner_id)
        person.token, person.device_id, person.generation = _NEW_TOKEN, 'D9', 9
        # A PC that has signed in and not yet negotiated is already unconfirmed.
        if state == 'connected':
            await person.connect()
        elif state != 'unconfirmed':
            await _enter(person, state)
    elif saved is not None:
        await _enter(person, state)
    response = await world.send(items)

    assert [code or 'accepted' for code in _codes(response)] == [outcome]


@pytest.mark.parametrize(('new', 'finalized', 'key_used', 'code', 'saved'), _TABLES['batch_request'])
async def test_a_request_is_refused_whole_before_it_is_recorded(
    person: Person, project: UUID, *, new: bool, finalized: bool, key_used: bool, code: str | None, saved: bool
) -> None:
    """A finalized round or a reused item key stores nothing, ahead of a profile that changed."""
    await person.connect()
    world = await _world(person, project, case_count=2)
    item = world.item()
    if key_used:
        assert (await world.send([item], key='earlier')).status_code == 202
        item = world.item(1) | {'itemKey': item['itemKey']}
    first = None if new else await world.send([item])
    if finalized:
        async with person.sessions.begin() as db:
            await db.execute(update(Round).values(status='finalized'))
    async with person.sessions() as db:
        before = await db.scalar(select(func.count()).select_from(RequestReplay)) or 0

    response = await world.send([item], seen=None if code is None else {'tc': world.ref('C', 9)})

    if code is None:
        assert response.status_code == 202, response.text
        assert first is None or response.json() == first.json()
    else:
        assert_contract_error(response, 409, code)
        assert_contract_error(await world.lookup(), 404, 'NOT_FOUND')
    async with person.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(RequestReplay)) == before + saved


# The code each reason refuses with, and how the heartbeat shows the two that the PC reports.
_REASONS = {
    'round_finalized': 'ROUND_FROZEN',
    'account_target': 'SUT_ACCOUNT_UNSUPPORTED',
    'attempt_changed': 'ATTEMPT_CHANGED',
    'generation': 'STALE_GENERATION',
    'connection': 'NOT_CONNECTED',
    'isolation': 'NOT_READY',
    'tc_profile': 'MODEL_UNAVAILABLE',
}
_REPORTED = {'isolation': 'isolation_not_ready', 'tc_profile': 'model_unavailable'}


@pytest.mark.parametrize(('faults', 'first'), _TABLES['batch_item_order'])
async def test_an_item_is_refused_for_the_first_reason(
    person: Person, project: UUID, monkeypatch: pytest.MonkeyPatch, faults: list[str], first: str
) -> None:
    """Record the request while all is well, then bring about every reason of the row at once."""
    if 'account_target' in faults:
        async with person.sessions.begin() as db:
            await db.execute(update(SutTarget).values(kind='account', test_account_ref=uuid4(), test_account_name='qa'))
    await person.connect()
    world = await _world(person, project)
    item = world.item(expected=5 if 'attempt_changed' in faults else 0)
    with monkeypatch.context() as fault:
        _fail_items(fault, set(world.cases))
        assert _states(await world.send([item])) == ['pending']

    if edits := [_block(_REPORTED[name], 'claude') for name in faults if name in _REPORTED]:
        await person.report(*edits)
    if 'connection' in faults:
        _silence(person)
    async with person.sessions.begin() as db:
        if 'generation' in faults:
            await _replace_pc(db, person.owner_id)
        if 'round_finalized' in faults:
            await db.execute(update(Round).values(status='finalized'))
    response = await world.send([item])

    assert _codes(response) == [_REASONS[first]]


async def _during(
    sessions: Factory,
    change: Callable[[AsyncSession], Awaitable[object]],
    send: Callable[[], Awaitable[httpx.Response]],
) -> httpx.Response:
    """Send while another transaction holds the locks its change needs, and commit once the request waits."""
    blocked = text('select exists(select from pg_locks where not granted and :pid=any(pg_blocking_pids(pid)))')
    async with asyncio.timeout(10):
        async with sessions.begin() as db:
            pid = await db.scalar(text('select pg_backend_pid()'))
            await change(db)
            pending = asyncio.ensure_future(send())
            async with sessions() as watcher:
                while not await watcher.scalar(blocked, {'pid': pid}):
                    assert not pending.done()
                    await asyncio.sleep(0.01)
                    await watcher.rollback()
        return await pending


async def _finalize(db: AsyncSession, world: World) -> None:
    await db.execute(select(Round).where(Round.id == UUID(world.round_id)).with_for_update())
    await db.execute(update(Round).values(status='finalized'))


async def _save_profile(db: AsyncSession, world: World) -> None:
    owner = world.person.owner_id
    await accounts.lock_accounts(db, [owner])
    await accounts.update_profile(db, owner, world.profiles['C'], provider='claude', model='mock-exec', effort='high')


async def _remove_profile(db: AsyncSession, world: World) -> None:
    await accounts.lock_accounts(db, [world.person.owner_id])
    await accounts.archive_profile(db, world.person.owner_id, world.profiles['C'], now=START)


async def _choose_other(db: AsyncSession, world: World) -> None:
    owner = world.person.owner_id
    await accounts.lock_accounts(db, [owner])
    await execution_rounds.choose_profile(db, UUID(world.round_id), owner, 'tc', world.profiles['E'])


async def _disable_provider(db: AsyncSession, world: World) -> None:
    owner = world.person.owner_id
    await accounts.lock_accounts(db, [owner])
    await user_daemon.lock_view(db, owner)
    await user_daemon.save_provider_setting(db, owner, user_daemon.ProviderSetting('claude', 1, False))


@pytest.mark.fresh_db
@pytest.mark.parametrize(
    ('change', 'refused'),
    [
        (_save_profile, 'PROFILE_CHANGED'),
        (_remove_profile, 'PROFILE_UNAVAILABLE'),
        (_choose_other, 'PROFILE_CHANGED'),
    ],
)
async def test_a_profile_change_in_progress_refuses_the_request(
    person: Person, project: UUID, change: Callable[[AsyncSession, World], Awaitable[None]], refused: str
) -> None:
    """Never run with a profile other than the one the person saw."""
    await person.connect()
    world = await _world(person, project)

    response = await _during(person.sessions, lambda db: change(db, world), lambda: world.send([world.item()]))

    assert_contract_error(response, 409, refused)
    assert_contract_error(await world.lookup(), 404, 'NOT_FOUND')
    assert await world.runs() == []


@pytest.mark.fresh_db
async def test_acceptance_waits_for_a_provider_being_switched_off(person: Person, project: UUID) -> None:
    """A switch that commits first refuses every item."""
    await person.connect()
    world = await _world(person, project)

    response = await _during(
        person.sessions, lambda db: _disable_provider(db, world), lambda: world.send([world.item()])
    )

    assert response.status_code == 200, response.text
    assert _codes(response) == ['PROVIDER_DISABLED']
    assert await world.runs() == []


async def _change_pc(db: AsyncSession, world: World) -> None:
    owner = world.person.owner_id
    await accounts.lock_accounts(db, [owner])
    await user_daemon.lock_view(db, owner)
    await _replace_pc(db, owner)
    await db.flush()


@pytest.mark.fresh_db
@pytest.mark.parametrize(
    ('change', 'recorded', 'status', 'code'),
    [
        # Finalized before the record refuses the request; finalized after it refuses the item.
        (_finalize, False, 409, 'ROUND_FROZEN'),
        (_finalize, True, 200, 'ROUND_FROZEN'),
        # An item left pending does not reach the PC that replaces the one it was asked of.
        (_change_pc, True, 200, 'STALE_GENERATION'),
    ],
)
async def test_acceptance_waits_for_finalization_and_replacement(
    person: Person,
    project: UUID,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[AsyncSession, World], Awaitable[None]],
    *,
    recorded: bool,
    status: int,
    code: str,
) -> None:
    """Check the round and the PC again for each item under their locks."""
    await person.connect()
    world = await _world(person, project)
    item = world.item()
    if recorded:
        with monkeypatch.context() as fault:
            _fail_items(fault, set(world.cases))
            await world.send([item])

    response = await _during(person.sessions, lambda db: change(db, world), lambda: world.send([item]))

    assert response.status_code == status, response.text
    assert (response.json()['code'] if status == 409 else _codes(response)[0]) == code
    assert await world.runs() == []


async def test_a_resend_that_overlaps_the_first_request_adds_one_attempt(person: Person, project: UUID) -> None:
    """Settle each item once when the same request arrives twice at once."""
    await person.connect()
    world = await _world(person, project, case_count=2)
    items = [world.item(0), world.item(1)]

    async with asyncio.timeout(10):
        first, second = await asyncio.gather(world.send(items), world.send(items))

    assert first.json() == second.json()
    assert _states(first) == ['accepted', 'accepted']
    assert len(await world.runs()) == 2


async def _colleague(world: World, isolated_db: Factory) -> World:
    """Another person of the project, with their own connected PC and execution default, on the same round."""
    async with isolated_db.begin() as db:
        other = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other, project_id=world.project_id))
        builtin = await _set_builtin(db, other, 'tc_default', 'A')
    person = await with_pc(world.person.client, isolated_db, other, world.person.clock, token='other-device-token')
    await person.connect()
    return World(person, world.project_id, world.round_id, world.cases, {'A': builtin}, world.tool_id, {}, {'A': 1})


async def test_two_people_asking_for_the_same_tc_get_one_attempt(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Their accounts and PCs differ, so only the round locks can order them."""
    await person.connect()
    world = await _world(person, project)
    theirs = await _colleague(world, isolated_db)

    async with asyncio.timeout(10):
        responses = await asyncio.gather(world.send([world.item()]), theirs.send([theirs.item()]))

    assert sorted(_codes(response)[0] or 'accepted' for response in responses) == ['ATTEMPT_CHANGED', 'accepted']
    assert [(attempt, status) for _, attempt, status in await world.runs()] == [(1, 'waiting')]
    async with isolated_db() as db:
        assert len(list(await db.scalars(select(run_model.Snapshot)))) == 1


# The reference states of the table that an accepted run creates.
_ACCEPTED = {'waiting', 'assigned', 'running', 'pending_review', 'archived_history'}


async def _request_runs(world: World, held: set[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave one item unresolved and accept one run, as the reference states ask."""
    if 'batch_unresolved' in held:
        with monkeypatch.context() as fault:
            _fail_items(fault, {world.cases[1]})
            assert _states(await world.send([world.item(1)], key='unresolved')) == ['pending']
    if held & _ACCEPTED:
        assert _states(await world.send([world.item()])) == ['accepted']


@pytest.mark.parametrize(
    ('dispatch', 'provider', 'references', 'outcome'),
    [(True, *row) for row in _SWITCHES['provider_switch']]
    + [(False, *row) for row in _SWITCHES['provider_switch_review_held']],
)
async def test_a_provider_that_work_still_needs_stays_on(
    app: FastAPI,
    person: Person,
    project: UUID,
    monkeypatch: pytest.MonkeyPatch,
    *,
    dispatch: bool,
    provider: str,
    references: list[str],
    outcome: str,
) -> None:
    """Count unfinished runs, and their reviews only where reviews are dispatched; a pending item holds nothing.

    No work is assigned yet, so an assigned run reads as a waiting one. No review attempt exists yet, so the review
    service stands in for one in progress.
    """
    monkeypatch.setattr(app.state, 'review_dispatch_enabled', dispatch)
    await person.connect()
    if provider not in ('claude', 'codex'):
        assert_contract_error(await person.switch(provider, 0, enabled=False), 404, outcome)
        return
    other = 'codex' if provider == 'claude' else 'claude'
    held = set(references)
    world = await _world(person, project, case_count=2, chosen={}, unset=('A', 'B'))
    uses_it = held & {'batch_unresolved', 'waiting', 'assigned', 'running', 'archived_history', 'round_selection'}
    async with person.sessions.begin() as db:
        for letter, on, model in [
            ('X', provider if uses_it else other, 'mock-exec'),
            ('Y', provider if 'pending_review' in held else other, 'mock-review'),
            *([('Z', provider, 'mock-exec')] if 'idle_profile' in held else []),
        ]:
            world.profiles[letter] = await accounts.add_profile(
                db, person.owner_id, name=letter, provider=on, model=model, effort='low', memo=''
            )
    world.chosen, world.revisions = {'tc': 'X', 'review': 'Y'}, {'X': 1, 'Y': 1}
    await world.choose('tc', 'X')
    await world.choose('review', 'Y')
    await _request_runs(world, held, monkeypatch)
    async with person.sessions.begin() as db:
        if 'running' in held:
            await db.execute(update(run_model.Run).values(status='running'))
        if 'archived_history' in held:
            await db.execute(update(run_model.Run).values(status='aborted', ended_at=START))
            await accounts.archive_profile(db, person.owner_id, world.profiles['X'], now=START)
    if 'reviewing' in held:

        async def in_use(db: AsyncSession, owner_id: UUID, name: str) -> bool:  # ruff:ignore[unused-async]
            return name == provider

        monkeypatch.setattr(review_provider_use, 'provider_in_use', in_use)
    confirmed: list[str] = []
    if 'default' in held:
        value = {'provider': provider, 'model': 'mock-exec', 'reasoningEffort': None}
        assert (await person.save_default('tc_default', value)).status_code == 200
        confirmed = ['tc']
    before = (await person.stored(), await person.recorded())

    response = await person.switch(provider, 0, enabled=False, acknowledgedDefaults=confirmed)

    if outcome == 'disabled':
        assert response.status_code == 204, response.text
        return
    assert_contract_error(response, 409, outcome)
    assert (await person.stored(), await person.recorded()) == before


async def _left_pending(world: World, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record a request whose item a server fault leaves pending, and return it for a resend."""
    items = [world.item()]
    with monkeypatch.context() as fault:
        _fail_items(fault, set(world.cases))
        assert _states(await world.send(items)) == ['pending']
    return items


@pytest.mark.parametrize(('role', 'held', 'first', 'switched', 'outcome'), _TABLES['batch_provider_switch'])
async def test_a_pending_item_and_a_provider_being_switched_off(
    app: FastAPI,
    person: Person,
    project: UUID,
    monkeypatch: pytest.MonkeyPatch,
    *,
    role: str,
    held: bool,
    first: str,
    switched: str,
    outcome: str,
) -> None:
    """A pending item holds no provider; whichever of the switch and the resend commits first decides the other."""
    monkeypatch.setattr(app.state, 'review_dispatch_enabled', not held)
    await person.connect()
    world = await _world(person, project, unset=('A', 'B'))
    items = await _left_pending(world, monkeypatch)

    def switch() -> Awaitable[httpx.Response]:
        return person.switch({'tc': 'claude', 'review': 'codex'}[role], 0, enabled=False)

    if first == 'switch':
        off, resent = await switch(), await world.send(items)
    else:
        resent, off = await world.send(items), await switch()

    if switched == 'disabled':
        assert off.status_code == 204, off.text
    else:
        assert_contract_error(off, 409, switched)
    if outcome == 'accepted':
        assert _states(resent) == ['accepted']
        assert len(await world.runs()) == 1
    else:
        assert _codes(resent) == [outcome]
        assert await world.runs() == []


async def test_only_ones_own_work_holds_only_its_provider(person: Person, project: UUID, isolated_db: Factory) -> None:
    """A run of one's own holds the provider it uses; a colleague's run holds nothing of one's own."""
    await person.connect()
    world = await _world(person, project, case_count=2)
    theirs = await _colleague(world, isolated_db)
    assert _states(await theirs.send([theirs.item(0)])) == ['accepted']

    free = await person.switch('claude', 0, enabled=False, acknowledgedDefaults=['tc'])
    assert free.status_code == 204, free.text
    assert (await person.switch('claude', 1, enabled=True)).status_code == 204
    assert _states(await world.send([world.item(1)])) == ['accepted']

    assert_contract_error(
        await person.switch('claude', 2, enabled=False, acknowledgedDefaults=['tc']), 409, 'PROVIDER_IN_USE'
    )
    free = await person.switch('codex', 0, enabled=False, acknowledgedDefaults=['review'])
    assert free.status_code == 204, free.text


@pytest.mark.fresh_db
@pytest.mark.parametrize('resend', [False, True], ids=['first_send', 'resend'])
async def test_accepting_and_switching_off_at_once_lets_only_one_through(
    person: Person, project: UUID, monkeypatch: pytest.MonkeyPatch, *, resend: bool
) -> None:
    """Either the run is queued and the provider stays on, or the provider is off and nothing is queued."""
    await person.connect()
    world = await _world(person, project)
    items = await _left_pending(world, monkeypatch) if resend else [world.item()]

    async with asyncio.timeout(10):
        sent, switched = await asyncio.gather(
            world.send(items), person.switch('claude', 0, enabled=False, acknowledgedDefaults=['tc'])
        )

    if switched.status_code == 204:
        assert _codes(sent) == ['PROVIDER_DISABLED']
        assert await world.runs() == []
    else:
        assert_contract_error(switched, 409, 'PROVIDER_IN_USE')
        assert _states(sent) == ['accepted']


async def _queued(world: World) -> list[tuple[Any, ...]]:
    """Everything that identifies the queued work and what it will run."""
    async with world.person.sessions() as db:
        rows = await db.execute(
            select(run_model.Job, run_model.Run)
            .join(run_model.Run, run_model.Run.id == run_model.Job.run_id)
            .order_by(run_model.Job.queue_no)
        )
        return [
            (
                job.id,
                job.owner_id,
                job.queue_no,
                job.state,
                job.spec,
                job.spec_fingerprint,
                run.id,
                run.attempt,
                run.status,
                run.version,
            )
            for job, run in rows
        ]


async def test_a_pc_replacement_counts_the_waiting_runs_and_keeps_them(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Queued work waits for the new PC as it was accepted; only one's own is counted."""
    await person.connect()
    world = await _world(person, project, case_count=3)
    assert _states(await world.send([world.item(0), world.item(1)])) == ['accepted', 'accepted']
    theirs = await _colleague(world, isolated_db)
    assert _states(await theirs.send([theirs.item(2)])) == ['accepted']
    queued = await _queued(world)
    owner = Owner(person.client, isolated_db, person.owner_id, person.clock)
    await owner.sign_in()

    request = await owner.approve('D9', 'replace')

    counts = [request.prompt[name] for name in ('running', 'waiting', 'reviewing', 'waitingReview')]
    assert counts == [0, 2, 0, 0]
    assert (await person.view())['activeJobs'] == 0
    await owner.exchange(request)
    assert await _queued(world) == queued
