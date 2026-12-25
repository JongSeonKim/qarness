"""Shared fixtures, worlds and access changes for console execution tests."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
import pytest

from jsonschema import Draft202012Validator
from sqlalchemy import delete, select, text, update

from backend.app.catalog.model.projects import SutTarget
from backend.app.catalog.service import projects, test_cases, tools
from backend.app.console.model.changes import Change
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from backend.app.user.model import AccountPermission, AccountProject
from backend.app.user.service import accounts, add_human
from tests.support.console_accounts import API, ORIGIN, issue_session_headers
from tests.support.contract_tables import DAEMON_CONTROL
from tests.support.daemon_control import request_payload
from tests.support.daemon_owner import Owner
from tests.support.daemon_person import with_pc
from tests.support.stored_runs import place_run

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Coroutine, Generator
    from datetime import datetime

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.fixtures.web import WorkerConsoleApp
    from tests.support.daemon_person import Person

type Factory = async_sessionmaker[AsyncSession]

SUT = {'web': 'https://sut.example'}
# The two built-in profiles (A, B) and the added ones.
PROFILES = {
    'A': ('claude', 'mock-exec', None),
    'B': ('codex', 'mock-review', 'high'),
    'C': ('claude', 'mock-exec', 'low'),
    'D': ('codex', 'mock-review', 'medium'),
    'E': ('claude', 'mock-exec', 'high'),
}
_CLAIM_RESULT = Draft202012Validator({'$defs': DAEMON_CONTROL['$defs'], '$ref': '#/$defs/ClaimResult'})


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


@pytest.fixture(autouse=True)
def page_signing(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the borrowed app, assembled without one, the key that signs page keys."""
    signing = replace(app.state.audit_cursor_settings, cursor_key=b'synthetic-page-key')
    monkeypatch.setattr(app.state, 'audit_cursor_settings', signing)


@pytest.fixture
async def project(isolated_db: Factory, administrator: UUID) -> UUID:
    """A project whose target needs no test account."""
    async with isolated_db.begin() as db:
        project = await projects.create_project(db, key='QA', name='QA')
        db.add(SutTarget(project_id=project.id, name='web', url=SUT['web'], kind='none'))
        return project.id


@pytest.fixture
async def person(
    app: FastAPI, isolated_db: Factory, administrator: UUID, project: UUID, clock: list[datetime]
) -> AsyncGenerator[Person]:
    """A member of the project, whose access the administrator can take away, with one connected PC."""
    async with isolated_db.begin() as db:
        member = await add_human(db, email='member@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=member, project_id=project))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        person = await with_pc(client, isolated_db, member, clock)
        await person.connect()
        yield person


async def set_builtin(db: AsyncSession, owner: UUID, kind: str, letter: str) -> UUID:
    """Save one built-in profile's provider, model and effort from its letter."""
    profile_id = next(item.profile_id for item in await accounts.list_profiles(db, owner) if item.kind == kind)
    provider, model, effort = PROFILES[letter]
    await accounts.update_profile(db, owner, profile_id, provider=provider, model=model, effort=effort)
    return profile_id


async def save_again(db: AsyncSession, owner: UUID, profile_id: UUID, letter: str, revision: int) -> None:
    """Save the same value until the profile is at this revision."""
    provider, model, effort = PROFILES[letter]
    profile = await accounts.find_profile(db, owner, profile_id)
    assert profile is not None
    for _ in range(profile.revision, revision):
        await accounts.update_profile(db, owner, profile_id, provider=provider, model=model, effort=effort)


async def build_world(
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
                await set_builtin(db, owner, kind, letter)
        for letter in 'CDE':
            provider, model, effort = PROFILES[letter]
            profiles[letter] = await accounts.add_profile(
                db, owner, name=letter, provider=provider, model=model, effort=effort, memo=''
            )
        shown = {letter: 1 for letter in profiles if letter not in unset} | (revisions or {})
        for letter, revision in shown.items():
            await save_again(db, owner, profiles[letter], letter, revision)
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
    built = World(person, project, '', cases, profiles, tool.id, chosen, shown)
    body: dict[str, Any] = {'sutVersion': 'v1', 'sutUrls': SUT, 'tcIds': [str(tc) for tc in cases]}
    body['profiles'] = {role: str(profiles[letter]) for role, letter in chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{project}/rounds', headers=person.headers | {'Idempotency-Key': 'round'}, json=body
    )
    assert created.status_code == 201, created.text
    built.round_id = created.json()['roundId']
    return built


async def another_round(
    person: Person, world: World, *, project_id: UUID | None = None, cases: list[UUID] | None = None
) -> World:
    """One more round with the same profiles, by default of the same project and TCs."""
    project_id, cases = project_id or world.project_id, cases or world.cases
    body: dict[str, Any] = {'sutVersion': 'v1', 'sutUrls': SUT, 'tcIds': [str(case) for case in cases]}
    body['profiles'] = {role: str(world.profiles[letter]) for role, letter in world.chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{project_id}/rounds', headers=person.headers | {'Idempotency-Key': str(uuid4())}, json=body
    )
    assert created.status_code == 201, created.text
    return replace(world, project_id=project_id, round_id=created.json()['roundId'], cases=cases)


async def in_another_project(person: Person, world: World, *, key: str = 'QB', case_count: int = 1) -> World:
    """The same person with the same profiles in a round of another project."""
    owner = person.owner_id
    async with person.sessions.begin() as db:
        project = await projects.create_project(db, key=key, name=key)
        db.add(SutTarget(project_id=project.id, name='web', url=SUT['web'], kind='none'))
        db.add(AccountProject(account_id=owner, project_id=project.id))
        cases = []
        for number in range(case_count):
            content = test_cases.CaseContent(
                f'Logout {number}', 'Sign out', False, (test_cases.Step('Open', 'Shown.'),), ()
            )
            cases.append((await test_cases.create_case(db, project.id, content, actor_id=owner)).id)
    return await another_round(person, world, project_id=project.id, cases=cases)


async def place_attempt(
    world: World, isolated_db: Factory, tc: int, phase: str, *, expected: int = 0, verdict: str | None = None
) -> UUID:
    """Accept the next attempt of a case and store what makes it read as this phase."""
    response = await world.send([world.item(tc, expected=expected)], key=str(uuid4()))
    [item] = response.json()['items']
    assert item['state'] == 'accepted', response.text
    run_id = UUID(item['runId'])
    await place_run(isolated_db, world.person, run_id, phase)
    if verdict is not None:
        async with isolated_db.begin() as db:
            await db.execute(update(run_model.Run).where(run_model.Run.id == run_id).values(verdict=verdict))
    return run_id


async def next_round(person: Person, world: World, name: str, cases: list[UUID]) -> World:
    """One more round of the same project, holding these cases."""
    body = {'name': name, 'sutVersion': 'v1', 'sutUrls': SUT, 'tcIds': [str(case) for case in cases]}
    body['profiles'] = {role: str(world.profiles[letter]) for role, letter in world.chosen.items()}
    created = await person.client.post(
        f'{API}/projects/{world.project_id}/rounds',
        headers=person.headers | {'Idempotency-Key': str(uuid4())},
        json=body,
    )
    assert created.status_code == 201, created.text
    return World(
        person,
        world.project_id,
        created.json()['roundId'],
        cases,
        world.profiles,
        world.tool_id,
        world.chosen,
        world.revisions,
    )


async def send_control(
    person: Person, op: str, body: dict[str, Any], *, request_id: str | None = None
) -> dict[str, Any]:
    """Send one control request as the person's connected PC and return its JSON answer."""
    payload = request_payload(
        op=op,
        body=body,
        request_id=request_id or str(uuid4()),
        device_id=person.device_id,
        device_epoch=person.generation,
        session_id=person.session_id,
    )
    response = await person.client.post(
        '/v1/control', json=payload, headers={'Authorization': f'Bearer {person.token}'}
    )
    return response.json()


async def claim_work(
    person: Person, *, limit: int = 1, held: tuple[str, ...] = (), request_id: str | None = None
) -> list[dict[str, Any]]:
    """The assignments of one claim that the server answered."""
    body: dict[str, Any] = {'limit': limit, 'held_task_ids': list(held), 'held': []}
    answer = await send_control(person, 'tasks.claim', body, request_id=request_id)
    assert answer['ok'] is True, answer
    _CLAIM_RESULT.validate(answer['body'])
    assert answer['body']['missing'] == []
    return answer['body']['assignments']


async def accept_runs(world: World, count: int = 1) -> None:
    """Queue one run of each of the first ``count`` cases, in that order."""
    response = await world.send([world.item(number) for number in range(count)], key=str(uuid4()))
    assert [item['state'] for item in response.json()['items']] == ['accepted'] * count, response.text


async def queued_world(person: Person, project: UUID, count: int = 1) -> World:
    """Build a round with accepted runs for the first cases."""
    built = await build_world(person, project, case_count=count)
    await accept_runs(built, count)
    return built


async def other_member(
    person: Person, project: UUID, isolated_db: Factory, *, name: str = 'other', **hello: object
) -> tuple[Person, dict[str, Any]]:
    """One more member with a connected PC, and the profiles their run request shows.

    ``name`` tells several members apart and ``hello`` changes what the PC says when it connects.
    """
    async with isolated_db.begin() as db:
        other_id = await add_human(db, email=f'{name}@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other_id, project_id=project))
    other = await with_pc(person.client, isolated_db, other_id, person.clock, token=f'{name}-token')
    await other.hello(**hello)
    await other.report()
    await other.reconcile()
    async with isolated_db.begin() as db:
        profile_id = await set_builtin(db, other_id, 'tc_default', 'C')
        profile = await accounts.find_profile(db, other_id, profile_id)
        assert profile is not None
    return other, {'tc': {'profileId': str(profile_id), 'revision': profile.revision}, 'review': None}


async def request_new_attempt(world: World, headers: dict[str, str], seen: dict[str, Any]) -> str:
    """Request the second attempt of the world's first TC as whoever the headers sign in."""
    response = await world.person.client.post(
        f'{API}/rounds/{world.round_id}/runs',
        json={'expectedProfiles': seen, 'items': [world.item(0, expected=1)]},
        headers=headers | {'Idempotency-Key': str(uuid4())},
    )
    [item] = response.json()['items']
    assert item['state'] == 'accepted', response.text
    return item['runId']


async def job_rows(isolated_db: Factory) -> list[tuple[str, str | None, int]]:
    """Each job's state, wait reason and run version, in queue order."""
    query = (
        select(run_model.Job.state, run_model.Job.wait_reason, run_model.Run.version)
        .join(run_model.Run, run_model.Run.id == run_model.Job.run_id)
        .order_by(run_model.Job.queue_no)
    )
    async with isolated_db() as db:
        return [(state, reason, version) for state, reason, version in await db.execute(query)]


async def assignment_rows(isolated_db: Factory) -> list[tuple[int, int, str, bool, bool]]:
    """Each offer's number and generation, its PC, and whether it is open and its slot held."""
    query = (
        select(dispatch_model.Assignment, dispatch_model.Occupancy)
        .join(
            dispatch_model.Occupancy,
            (dispatch_model.Occupancy.job_id == dispatch_model.Assignment.job_id)
            & (dispatch_model.Occupancy.assignment_no == dispatch_model.Assignment.no),
        )
        .order_by(dispatch_model.Occupancy.reserved_at, dispatch_model.Assignment.no)
    )
    async with isolated_db() as db:
        return [
            (offer.no, offer.generation, offer.device_id, offer.closed_at is None, slot.released_at is None)
            for offer, slot in await db.execute(query)
        ]


async def run_signals(isolated_db: Factory) -> list[tuple[UUID, int]]:
    """Return the run-change signals' run IDs and versions in sequence."""
    query = select(Change.entity_id, Change.version).where(Change.type == 'run.changed').order_by(Change.seq)
    async with isolated_db() as db:
        return [(entity, version) for entity, version in await db.execute(query)]


async def link_account(isolated_db: Factory, world: World) -> None:
    """Attach a test-account reference to the round as if it were created with one."""
    async with isolated_db.begin() as db:
        # The reference is fixed at creation; only a test can put one on an existing round.
        await db.execute(text('ALTER TABLE qa_round DISABLE TRIGGER preserve_round'))
        await db.execute(
            update(Round).where(Round.id == UUID(world.round_id)).values(account_snapshot_ref={'web': str(uuid4())})
        )
        await db.execute(text('ALTER TABLE qa_round ENABLE TRIGGER preserve_round'))


async def deny_permission(person: Person) -> None:
    """Deny the person the permission to write QA data."""
    async with person.sessions.begin() as db:
        db.add(AccountPermission(account_id=person.owner_id, code='console.qa.write', effect='deny'))


async def leave_project(person: Person) -> None:
    """Remove the person from every project."""
    async with person.sessions.begin() as db:
        await db.execute(delete(AccountProject).where(AccountProject.account_id == person.owner_id))


def owner_of(person: Person) -> Owner:
    """The person's signed-in browser, which approves and revokes their PCs."""
    owner = Owner(person.client, person.sessions, person.owner_id, person.clock)
    owner.headers = person.headers
    return owner


async def replace_pc(person: Person, _project: UUID, _administrator: UUID) -> Callable[[], Coroutine[Any, Any, Any]]:
    """Approve a replacement PC and return the change that exchanges it."""
    owner = owner_of(person)
    request = await owner.approve('D3', 'replace')

    async def change() -> None:
        await owner.exchange(request)

    return change


async def disconnect_pc(  # ruff:ignore[unused-async]
    person: Person, _project: UUID, _administrator: UUID
) -> Callable[[], Coroutine[Any, Any, Any]]:
    """Return the change that disconnects the person's PC."""

    async def change() -> None:
        response = await person.client.post(
            f'{API}/me/daemon/revoke', headers=person.headers, json={'deviceId': 'D2', 'expectedGeneration': 8}
        )
        assert response.status_code == 204, response.text

    return change


async def remove_from_project(
    person: Person, _project: UUID, administrator: UUID
) -> Callable[[], Coroutine[Any, Any, Any]]:
    """Return the change that removes the person from all projects."""
    headers = await issue_session_headers(person.sessions, administrator)

    async def change() -> None:
        response = await person.client.put(
            f'{API}/users/{person.owner_id}/projects', headers=headers, json={'projectIds': []}
        )
        assert response.status_code == 204, response.text

    return change


async def disable_account(
    person: Person, _project: UUID, administrator: UUID
) -> Callable[[], Coroutine[Any, Any, Any]]:
    """Return the change that disables the person's account."""
    headers = await issue_session_headers(person.sessions, administrator)

    async def change() -> None:
        response = await person.client.post(
            f'{API}/users/{person.owner_id}/disable', headers=headers, json={'expectedVersion': 1}
        )
        assert response.status_code == 204, response.text

    return change
