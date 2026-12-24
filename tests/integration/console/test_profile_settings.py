import asyncio
import json
import unicodedata

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx
import pytest
import yaml

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import func, select, text

from backend.app.console.model.changes import Change
from backend.app.console.service import environment as console_environment
from backend.app.execution.service import provider_use as run_provider_use
from backend.app.review.service import provider_use as review_provider_use
from backend.app.system.model import Audit, RequestReplay
from backend.app.system.service import replay
from backend.app.user.model import Account, AgentProfile, DaemonOwner, DaemonRegistration, ProviderPolicy
from backend.app.user.service import add_human
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import (
    API,
    ORIGIN,
    ORIGIN_HEADER,
    assert_contract_error,
    issue_session_headers,
)
from tests.support.daemon_control import request_payload

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Generator
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.fixtures.web import WorkerConsoleApp

pytestmark = pytest.mark.integration

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures'
_BEAT = json.loads((_FIXTURES / 'daemon/session-heartbeat.json').read_text(encoding='utf-8'))
_STEPS = {step['id']: step for step in _BEAT['steps']}
_TABLES = yaml.safe_load((_FIXTURES / 'contracts/environment.yaml').read_text(encoding='utf-8'))
_CONTRACT = yaml.safe_load((_FIXTURES / 'contracts/environment-contract.yaml').read_text(encoding='utf-8'))
_VIEW = Draft202012Validator(
    {'$defs': _CONTRACT['$defs'], '$ref': '#/$defs/ConsoleView'}, format_checker=FormatChecker()
)
_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_TOKEN = 'example-device-token'
_PROFILES = f'{API}/me/daemon/profiles'
# The web's provider names and the ones the PC reports.
_DAEMON_PROVIDERS = {'claude': 'claude_code', 'codex': 'codex'}
_SETTINGS = {'provider': 'claude', 'model': 'mock-exec', 'reasoningEffort': None}
_REVIEW_SETTINGS = {'provider': 'codex', 'model': 'mock-review', 'reasoningEffort': 'high'}
_ADDED = {'name': 'smoke', 'provider': 'codex', 'model': 'mock-exec', 'reasoningEffort': 'low', 'memo': 'private memo'}

type Edit = Callable[[dict[str, Any]], None]


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _provider(body: dict[str, Any], web_name: str) -> dict[str, Any]:
    return next(item for item in body['providers'] if item['provider'] == _DAEMON_PROVIDERS[web_name])


def _login_expired(web_name: str) -> Edit:
    def edit(body: dict[str, Any]) -> None:
        provider = _provider(body, web_name)
        provider['login'] = 'expired'
        for role in provider['roles']:
            role.update(ready=False, reason='login_expired')

    return edit


class Person:
    """One signed-in person, their PC and the console requests they send."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        sessions: async_sessionmaker[AsyncSession],
        owner_id: UUID,
        headers: dict[str, str],
        clock: list[datetime],
        token: str = _TOKEN,
    ) -> None:
        self.client = client
        self.sessions = sessions
        self.owner_id = owner_id
        self.headers = headers
        self.clock = clock
        self.token = token
        self.session_id = ''
        self.sequence = 0

    async def _control(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = await self.client.post(
            '/v1/control', json=payload, headers={'Authorization': f'Bearer {self.token}'}
        )
        assert response.status_code == 200, response.text
        assert response.json()['ok'] is True, response.text
        return response.json()['body']

    async def hello(self) -> None:
        body = _STEPS['hello']['request']['body']
        answer = await self._control(request_payload(op='session.hello', body=body, request_id=str(uuid4())))
        self.session_id = answer['session_id']
        self.sequence = 0

    async def report(self, *edits: Edit, observed_at: datetime | None = None) -> None:
        """Send one heartbeat observed now, changed as the test needs."""
        stamp = _iso(observed_at or self.clock[0])
        example = _STEPS['beat-1']
        body = json.loads(json.dumps(example['request']['body']).replace(example['at'], stamp))
        self.sequence += 1
        body['heartbeat_seq'] = self.sequence
        # The example keeps a Claude slot busy, which would turn every ready judgement into a wait.
        for usage in body['capacity']['providers']:
            usage['used'] = 0
        for edit in edits:
            edit(body)
        payload = request_payload(op='session.heartbeat', body=body, request_id=str(uuid4()))
        await self._control(payload | {'session_id': self.session_id})

    async def connect(self, *edits: Edit) -> None:
        await self.hello()
        await self.report(*edits)

    async def view(self) -> dict[str, Any]:
        response = await self.client.get(f'{API}/me/daemon', headers=self.headers)
        assert response.status_code == 200, response.text
        _VIEW.validate(response.json())
        return response.json()

    async def profile(self, kind: str) -> dict[str, Any]:
        return next(item for item in (await self.view())['profiles'] if item['kind'] == kind)

    async def write(self, method: str, url: str, body: dict[str, Any], *, key: str | None = None) -> httpx.Response:
        return await self.client.request(
            method,
            url,
            json={'deviceId': 'D2', 'generation': 8} | body,
            headers=self.headers | {'Idempotency-Key': key or str(uuid4())},
        )

    async def create(self, value: dict[str, Any], *, key: str | None = None) -> httpx.Response:
        return await self.write('POST', _PROFILES, {'value': value}, key=key)

    async def save(
        self, profile_id: str, expected: int, value: dict[str, Any], *, key: str | None = None, **body: Any
    ) -> httpx.Response:
        sent = {'expectedRevision': expected, 'value': value} | body
        return await self.write('PUT', f'{_PROFILES}/{profile_id}', sent, key=key)

    async def save_default(self, kind: str, value: dict[str, Any], *, expected: int = 0) -> httpx.Response:
        return await self.save((await self.profile(kind))['profileId'], expected, value)

    async def archive(self, profile_id: str, expected: int, *, key: str | None = None) -> httpx.Response:
        return await self.write('POST', f'{_PROFILES}/{profile_id}/archive', {'expectedRevision': expected}, key=key)

    async def switch(
        self, provider: str, expected: int, *, enabled: bool, key: str | None = None, **body: Any
    ) -> httpx.Response:
        sent = {'expectedRevision': expected, 'enabled': enabled} | body
        return await self.write('PUT', f'{API}/me/daemon/providers/{provider}', sent, key=key)

    async def recorded(self) -> tuple[list[str], int]:
        """The change signals and the number of saved-setting audit records."""
        async with self.sessions() as db:
            changes = list(await db.scalars(select(Change.type).where(Change.id == self.owner_id).order_by(Change.seq)))
            audits = list(await db.scalars(select(Audit).where(Audit.event == 'defaults_saved')))
        return changes, len(audits)

    async def stored(self) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], int]:
        """Everything a settings write may change."""
        async with self.sessions() as db:
            profiles = await db.scalars(select(AgentProfile).order_by(AgentProfile.id))
            policies = await db.scalars(select(ProviderPolicy).order_by(ProviderPolicy.provider))
            answers = await db.scalar(select(func.count()).select_from(RequestReplay)) or 0
            return (
                [(row.id, row.revision, row.provider, row.model, row.name, row.archived_at) for row in profiles],
                [(row.provider, row.revision, row.enabled) for row in policies],
                answers,
            )


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Patch the daemon service clock to a mutable test time."""
    now = [_START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


@pytest.fixture
def app(worker_console_app: WorkerConsoleApp) -> Generator[FastAPI]:
    """Serve both the console and the PC endpoints from one borrowed app."""
    with worker_console_app.borrow() as borrowed:
        yield borrowed


async def _with_pc(
    client: httpx.AsyncClient,
    sessions: async_sessionmaker[AsyncSession],
    owner_id: UUID,
    clock: list[datetime],
    token: str = _TOKEN,
) -> Person:
    async with sessions.begin() as db:
        (await db.get_one(DaemonOwner, owner_id)).last_epoch = 8
        db.add(
            DaemonRegistration(
                owner_id=owner_id,
                epoch=8,
                device_id='D2',
                device_name='모의 · Desk 2',
                os='macos',
                arch='arm64',
                approved_at=_START,
                credential_hash=sha256(token.encode()).digest(),
                credential_expires_at=_START + timedelta(days=30),
            )
        )
    headers = await issue_session_headers(sessions, owner_id)
    return Person(client, sessions, owner_id, headers, clock, token)


@pytest.fixture
async def person(
    app: FastAPI, isolated_db: async_sessionmaker[AsyncSession], administrator: UUID, clock: list[datetime]
) -> AsyncGenerator[Person]:
    """The administrator with one registered PC that has not connected yet."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        yield await _with_pc(client, isolated_db, administrator, clock)


async def _other_account(person: Person) -> UUID:
    async with person.sessions.begin() as db:
        return await add_human(db, email='other@example.org', hashed_password='fixture', role='user')


@pytest.fixture
def review_enabled(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Open AI review on this deployment."""
    monkeypatch.setattr(app.state, 'review_dispatch_enabled', True)


async def test_the_first_save_makes_the_default_runnable_and_completes_setup_once(person: Person) -> None:
    """Commit the value, one audit record and one signal, and keep the first completion time."""
    await person.connect()
    assert (await person.view())['tcExecution'] == {'state': 'blocked', 'reason': 'tc_unset'}
    signals, _ = await person.recorded()
    person.clock[0] += timedelta(seconds=1)

    tc_default = (await person.profile('tc_default'))['profileId']
    response = await person.save(tc_default, 0, _SETTINGS)

    assert (response.status_code, response.json()) == (200, {'profileId': tc_default, 'revision': 1})
    view = await person.view()
    assert view['tcExecution'] == {'state': 'ready', 'reason': None}
    completed = view['setupCompletedAt']
    assert completed == '2026-12-23T01:00:01Z'
    await console_environment.sweep_views(person.sessions, review_dispatch_enabled=False)
    assert await person.recorded() == ([*signals, 'daemon.profiles_changed'], 1)
    async with person.sessions() as db:
        record = await db.scalar(select(Audit).where(Audit.event == 'defaults_saved'))
        assert record is not None
        assert (record.source, record.subject_type, record.actor_id, record.subject_id) == (
            'web',
            'user',
            person.owner_id,
            person.owner_id,
        )
        assert record.details == {'actorRole': 'admin'}

    # Losing support and regaining it later neither clears nor moves the record.
    person.clock[0] += timedelta(seconds=10)
    await person.report(_login_expired('claude'))
    assert (await person.view())['setupCompletedAt'] == completed
    person.clock[0] += timedelta(seconds=10)
    await person.report()
    assert (await person.view())['setupCompletedAt'] == completed


@pytest.mark.usefixtures('review_enabled')
async def test_setup_can_first_complete_when_a_heartbeat_arrives(person: Person) -> None:
    """With review open, ask for both defaults, and record the moment a later report supports them."""
    await person.connect()
    assert (await person.save_default('tc_default', _SETTINGS)).status_code == 200
    assert (await person.view())['setupCompletedAt'] is None
    person.clock[0] += timedelta(seconds=10)
    await person.report(_login_expired('claude'))
    assert (await person.save_default('review_default', _REVIEW_SETTINGS)).status_code == 200
    assert (await person.view())['setupCompletedAt'] is None
    signals, _ = await person.recorded()

    person.clock[0] += timedelta(seconds=10)
    # A web request holding the account must not make this heartbeat wait, or the two could deadlock.
    async with person.sessions.begin() as web_write:
        await web_write.get_one(Account, person.owner_id, with_for_update=True)
        await asyncio.wait_for(person.report(), timeout=5)

    assert (await person.view())['setupCompletedAt'] == '2026-12-23T01:00:20Z'
    assert (await person.recorded())[0] == [*signals, 'daemon.readiness_changed']


async def test_two_saves_of_the_same_revision_apply_only_one(person: Person) -> None:
    """Serialize concurrent first saves so that the loser changes and records nothing."""
    await person.connect()
    profile_id = (await person.profile('tc_default'))['profileId']
    signals, _ = await person.recorded()

    first, second = await asyncio.gather(
        person.save(profile_id, 0, _SETTINGS),
        person.save(profile_id, 0, _SETTINGS | {'model': 'mock-exec', 'reasoningEffort': 'high'}),
    )

    saved, refused = sorted((first, second), key=lambda response: response.status_code)
    assert saved.status_code == 200
    assert_contract_error(refused, 409, 'STALE_REVISION')
    assert (await person.profile('tc_default'))['revision'] == 1
    assert await person.recorded() == ([*signals, 'daemon.profiles_changed'], 1)


async def test_a_resent_request_gets_the_first_answer(person: Person) -> None:
    """Answer the same key and body from storage, and refuse the key for anything else."""
    await person.connect()
    created = await asyncio.gather(person.create(_ADDED, key='add-1'), person.create(_ADDED, key='add-1'))
    assert [response.status_code for response in created] == [201, 201]
    assert created[0].json() == created[1].json()
    profile_id = created[0].json()['profileId']
    recorded = await person.recorded()

    assert_contract_error(await person.create(_ADDED | {'name': 'other'}, key='add-1'), 409, 'REQUEST_CHANGED')
    assert_contract_error(await person.save(profile_id, 1, _ADDED, key='add-1'), 409, 'REQUEST_CHANGED')
    assert await person.recorded() == recorded

    changed = await person.save(profile_id, 1, _ADDED | {'memo': 'second'}, key='save-1')
    assert changed.json() == {'profileId': profile_id, 'revision': 2}
    recorded = await person.recorded()
    # The PC has gone and the revision has moved on: the first answer still stands.
    person.clock[0] += timedelta(seconds=300)
    replayed = await person.save(profile_id, 1, _ADDED | {'memo': 'second'}, key='save-1')
    assert (replayed.status_code, replayed.json()) == (200, changed.json())
    assert (await person.create(_ADDED, key='add-1')).json() == created[0].json()
    assert await person.recorded() == recorded


async def test_an_added_profile_is_named_once_and_hidden_when_archived(person: Person) -> None:
    """Keep names unique among live added profiles, and free the name of an archived one."""
    await person.connect()
    profile_id = (await person.create(_ADDED)).json()['profileId']
    shown = await person.profile('custom')
    assert shown['value'] == _ADDED
    assert (shown['tcExecution'], shown['reviewReadiness']) == ({'state': 'ready', 'reason': None}, 'review_held')
    assert_contract_error(await person.create(_ADDED | {'name': '  SMOKE '}), 409, 'PROFILE_NAME_TAKEN')
    other_id = (await person.create(_ADDED | {'name': 'Ünit'})).json()['profileId']
    decomposed = _ADDED | {'name': 'u\u0308NIT'}
    assert_contract_error(await person.create(decomposed), 409, 'PROFILE_NAME_TAKEN')
    assert_contract_error(await person.save(other_id, 1, _ADDED), 409, 'PROFILE_NAME_TAKEN')
    assert (await person.save(profile_id, 1, _ADDED | {'name': 'Smoke'})).json()['revision'] == 2

    assert_contract_error(await person.archive(profile_id, 1), 409, 'STALE_REVISION')
    archived = await person.archive(profile_id, 2, key='archive-1')
    assert (archived.status_code, archived.content) == (204, b'')
    assert (await person.archive(profile_id, 2, key='archive-1')).status_code == 204
    assert [item['profileId'] for item in (await person.view())['profiles'] if item['kind'] == 'custom'] == [other_id]
    assert_contract_error(await person.save(profile_id, 2, _ADDED), 404, 'NOT_FOUND')
    assert_contract_error(await person.archive(profile_id, 2), 404, 'NOT_FOUND')
    assert (await person.create(_ADDED)).status_code == 201
    assert (await person.create(_ADDED | {'name': '검수'})).status_code == 201
    jamo = _ADDED | {'name': unicodedata.normalize('NFD', '검수')}
    assert_contract_error(await person.create(jamo), 409, 'PROFILE_NAME_TAKEN')


@pytest.mark.parametrize(('kind', 'stored', 'expected', 'outcome'), _TABLES['builtin_write'])
async def test_revisions_follow_the_contract_table(
    person: Person, kind: str, stored: int, expected: int, outcome: int | str
) -> None:
    """Check the revision on every write, the first one included."""
    await person.connect()
    value = {'tc_default': _SETTINGS, 'review_default': _REVIEW_SETTINGS, 'custom': _ADDED}[kind]
    if kind == 'custom':
        profile_id = (await person.create(value)).json()['profileId']
        current = 1
    else:
        profile_id = (await person.profile(kind))['profileId']
        current = 0
    for revision in range(current, stored):
        assert (await person.save(profile_id, revision, value)).status_code == 200

    response = await person.save(profile_id, expected, value)

    if isinstance(outcome, int):
        assert response.json() == {'profileId': profile_id, 'revision': outcome}
    else:
        assert_contract_error(response, 409, outcome)


def _without_default_effort(body: dict[str, Any]) -> None:
    for model in _provider(body, 'claude')['models']:
        del model['default_effort']


def _not_installed(body: dict[str, Any]) -> None:
    _provider(body, 'claude').update(installed=False, version=None, models=[])


def _stale_probe(body: dict[str, Any]) -> None:
    _provider(body, 'claude')['observed_at'] = _iso(_START - timedelta(seconds=60))


@pytest.mark.parametrize(
    ('edit', 'value', 'status', 'code'),
    [
        (None, _SETTINGS | {'model': 'gone'}, 422, 'INVALID_MODEL'),
        # A model reported for the other role only is not a candidate for this default.
        (None, _SETTINGS | {'model': 'mock-review'}, 422, 'INVALID_MODEL'),
        (None, _SETTINGS | {'reasoningEffort': 'xhigh'}, 422, 'INVALID_EFFORT'),
        (None, _SETTINGS | {'reasoningEffort': 'max'}, 422, 'INVALID_PAYLOAD'),
        (_without_default_effort, _SETTINGS, 422, 'INVALID_EFFORT'),
        (_not_installed, _SETTINGS, 409, 'PROVIDER_NOT_INSTALLED'),
        (_login_expired('claude'), _SETTINGS, 409, 'LOGIN_REQUIRED'),
        (_stale_probe, _SETTINGS, 409, 'LOGIN_REQUIRED'),
        # A built-in profile takes its settings only, and no value can be cleared.
        (None, _ADDED, 422, 'INVALID_PAYLOAD'),
        (None, _SETTINGS | {'name': 'renamed'}, 422, 'INVALID_PAYLOAD'),
        (None, _SETTINGS | {'model': None}, 422, 'INVALID_PAYLOAD'),
    ],
)
async def test_a_value_the_pc_does_not_offer_is_refused(
    person: Person, edit: Edit | None, value: dict[str, Any], status: int, code: str
) -> None:
    """Judge a save against the current PC's candidates and store nothing when it fails."""
    await person.connect(*([edit] if edit is not None else []))
    profile_id = (await person.profile('tc_default'))['profileId']
    before = (await person.stored(), await person.recorded())

    assert_contract_error(await person.save(profile_id, 0, value), status, code)

    assert (await person.stored(), await person.recorded()) == before


@pytest.mark.parametrize(
    ('body', 'silence', 'code'),
    [
        ({'generation': 7}, 0, 'STALE_GENERATION'),
        ({'generation': 9}, 0, 'STALE_GENERATION'),
        ({'deviceId': 'D1'}, 0, 'STALE_GENERATION'),
        ({}, 45, 'NOT_CONNECTED'),
        ({}, 90, 'NOT_CONNECTED'),
    ],
)
async def test_every_write_requires_the_current_connected_pc(
    person: Person, body: dict[str, Any], silence: int, code: str
) -> None:
    """Refuse all four operations for another generation or a PC that is not connected."""
    await person.connect()
    added = (await person.create(_ADDED)).json()['profileId']
    default = (await person.profile('tc_default'))['profileId']
    before = (await person.stored(), await person.recorded())
    person.clock[0] += timedelta(seconds=silence)

    refusals = (
        await person.write('POST', _PROFILES, {'value': _ADDED | {'name': 'other'}} | body),
        await person.save(default, 0, _SETTINGS, **body),
        await person.write('POST', f'{_PROFILES}/{added}/archive', {'expectedRevision': 1} | body),
        await person.switch('claude', 0, enabled=False, **body),
    )

    for response in refusals:
        assert_contract_error(response, 409, code)
    assert (await person.stored(), await person.recorded()) == before


async def test_an_incompatible_pc_takes_no_writes(person: Person) -> None:
    """Ask for an update instead of saving against a PC that cannot run the value."""
    await person.connect()
    profile_id = (await person.profile('tc_default'))['profileId']
    async with person.sessions.begin() as db:
        (await db.get_one(DaemonRegistration, (person.owner_id, 8))).update_reason = 'capability'

    assert_contract_error(await person.save(profile_id, 0, _SETTINGS), 409, 'UPDATE_REQUIRED')


async def test_only_the_person_changes_their_own_settings(person: Person) -> None:
    """Refuse other credentials, other people's profiles and requests without the write checks."""
    await person.connect()
    other = await _other_account(person)
    async with person.sessions() as db:
        foreign = await db.scalar(
            select(AgentProfile.id).where(AgentProfile.owner_id == other, AgentProfile.kind == 'tc_default')
        )
    profile_id = (await person.profile('tc_default'))['profileId']
    before = (await person.stored(), await person.recorded())
    body = {'deviceId': 'D2', 'generation': 8, 'expectedRevision': 0, 'value': _SETTINGS}
    url = f'{_PROFILES}/{profile_id}'
    key = {'Idempotency-Key': 'k'}

    assert_contract_error(await person.save(str(foreign), 0, _SETTINGS), 404, 'NOT_FOUND')
    for credential in (_TOKEN, 'author-key'):
        response = await person.client.put(
            url, json=body, headers=ORIGIN_HEADER | key | {'Authorization': f'Bearer {credential}'}
        )
        assert_contract_error(response, 403, 'WRONG_OWNER')
    without_origin = {name: value for name, value in person.headers.items() if name != 'Origin'}
    response = await person.client.put(url, json=body, headers=without_origin | key)
    assert_contract_error(response, 403, 'ORIGIN_MISMATCH')
    for headers in (person.headers, person.headers | {'Idempotency-Key': ' '}):
        response = await person.client.put(url, json=body, headers=headers)
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')
    for name, memo in (('a\x00', ''), ('smoke', 'm\x00'), ('  ', ''), ('smoke', 'm' * 501), ('n' * 65, '')):
        response = await person.create(_ADDED | {'name': name, 'memo': memo})
        assert_contract_error(response, 422, 'INVALID_PAYLOAD')
        assert 'mmm' not in response.text

    assert (await person.stored(), await person.recorded()) == before


async def test_built_in_profiles_are_never_archived(person: Person) -> None:
    """Refuse to remove either built-in profile."""
    await person.connect()
    for kind in ('tc_default', 'review_default'):
        profile_id = (await person.profile(kind))['profileId']
        assert_contract_error(await person.archive(profile_id, 0), 409, 'BUILTIN_PROFILE')


@pytest.mark.parametrize(('current', 'confirmed', 'outcome'), _TABLES['web_default_confirmation'])
async def test_switching_off_compares_the_confirmed_defaults(
    person: Person, current: list[str], confirmed: list[str] | None, outcome: str
) -> None:
    """Recompute which defaults use the provider and refuse a confirmation that saw something else."""
    await person.connect()
    for role, kind, model in (('tc', 'tc_default', 'mock-exec'), ('review', 'review_default', 'mock-review')):
        provider = 'codex' if role in current else 'claude'
        value = {'provider': provider, 'model': model, 'reasoningEffort': None}
        assert (await person.save_default(kind, value)).status_code == 200
    body: dict[str, Any] = {} if confirmed is None else {'acknowledgedDefaults': confirmed}

    response = await person.switch('codex', 0, enabled=False, **body)

    if outcome == 'disabled':
        assert response.status_code == 204, response.text
    else:
        assert_contract_error(response, 409, outcome)
    assert (await person.view())['providers']['codex']['enabled'] is (outcome != 'disabled')


@pytest.mark.parametrize(('provider', 'tc_saved', 'review_saved', 'affected'), _TABLES['web_builtin_impact'])
async def test_only_saved_defaults_of_the_provider_are_affected(
    person: Person, provider: str, tc_saved: str | None, review_saved: str | None, affected: list[str]
) -> None:
    """Ask to confirm only the saved defaults that use the provider."""
    await person.connect()
    for kind, saved, model in (
        ('tc_default', tc_saved, 'mock-exec'),
        ('review_default', review_saved, 'mock-review'),
    ):
        if saved is not None:
            value = {'provider': saved, 'model': model, 'reasoningEffort': None}
            assert (await person.save_default(kind, value)).status_code == 200

    response = await person.switch(provider, 0, enabled=False, acknowledgedDefaults=affected)

    assert response.status_code == 204, response.text


@pytest.mark.parametrize(('provider', 'references', 'outcome'), _TABLES['provider_switch'])
async def test_a_provider_that_work_still_needs_stays_on(
    person: Person, monkeypatch: pytest.MonkeyPatch, provider: str, references: list[str], outcome: str
) -> None:
    """Ask the run and review services, standing in for work that does not exist yet."""
    held = {
        run_provider_use: {'batch_unresolved', 'waiting', 'assigned', 'running'},
        review_provider_use: {'pending_review', 'reviewing'},
    }
    for service, states in held.items():
        answer = bool(states & set(references))

        async def in_use(db: AsyncSession, owner_id: UUID, name: str, *, answer: bool = answer) -> bool:  # ruff:ignore[unused-async]
            assert (owner_id, name) == (person.owner_id, provider)
            return answer

        monkeypatch.setattr(service, 'provider_in_use', in_use)
    await person.connect()
    confirmed: list[str] = []
    if 'default' in references:
        value = {'provider': provider, 'model': 'mock-exec', 'reasoningEffort': None}
        assert (await person.save_default('tc_default', value)).status_code == 200
        confirmed = ['tc']
    before = (await person.stored(), await person.recorded())

    response = await person.switch(provider, 0, enabled=False, acknowledgedDefaults=confirmed)

    if outcome == 'disabled':
        assert response.status_code == 204, response.text
        return
    assert_contract_error(response, 404 if outcome == 'NOT_FOUND' else 409, outcome)
    assert (await person.stored(), await person.recorded()) == before


async def test_a_switched_off_provider_keeps_the_saved_values(person: Person) -> None:
    """Block new runs and saves for the provider while its profiles stay as they were."""
    await person.connect()
    assert (await person.save_default('tc_default', _SETTINGS)).status_code == 200
    signals, audits = await person.recorded()

    assert (await person.switch('claude', 0, enabled=False, acknowledgedDefaults=['tc'])).status_code == 204

    view = await person.view()
    claude = view['providers']['claude']
    assert (claude['enabled'], claude['revision'], claude['models']) == (False, 1, [])
    assert view['tcExecution'] == {'state': 'blocked', 'reason': 'provider_disabled'}
    assert (await person.profile('tc_default'))['value']['model'] == 'mock-exec'
    await console_environment.sweep_views(person.sessions, review_dispatch_enabled=False)
    assert await person.recorded() == ([*signals, 'daemon.profiles_changed'], audits + 1)
    profile_id = (await person.profile('tc_default'))['profileId']
    assert_contract_error(await person.save(profile_id, 1, _SETTINGS), 409, 'PROVIDER_DISABLED')
    assert_contract_error(await person.switch('claude', 0, enabled=True), 409, 'STALE_REVISION')
    response = await person.switch('claude', 1, enabled=True, acknowledgedDefaults=[])
    assert_contract_error(response, 422, 'INVALID_PAYLOAD')
    # Moving the default to a provider that is on remains possible.
    assert (await person.save(profile_id, 1, _SETTINGS | {'provider': 'codex'})).status_code == 200


async def test_a_provider_switched_back_on_is_judged_by_its_latest_report(person: Person) -> None:
    """Use a report under 60 seconds old at once, even one made before the switch, and no older one."""
    await person.connect()
    assert (await person.save_default('tc_default', _SETTINGS)).status_code == 200
    profile_id = (await person.profile('tc_default'))['profileId']

    async def state() -> tuple[str, str]:
        view = await person.view()
        return view['providers']['claude']['installation'], view['tcExecution']['reason'] or 'ready'

    assert (await person.switch('claude', 0, enabled=False, acknowledgedDefaults=['tc'])).status_code == 204
    person.clock[0] += timedelta(seconds=1)
    assert (await person.switch('claude', 1, enabled=True)).status_code == 204

    assert await state() == ('installed', 'ready')
    assert (await person.save(profile_id, 1, _SETTINGS)).status_code == 200

    assert (await person.switch('claude', 2, enabled=False, acknowledgedDefaults=['tc'])).status_code == 204
    person.clock[0] += timedelta(seconds=59)
    # The PC stays connected, but still repeats what it saw of this provider before.
    await person.report(lambda body: _provider(body, 'claude').update(observed_at=_iso(_START)))
    assert (await person.switch('claude', 3, enabled=True)).status_code == 204

    assert await state() == ('unknown', 'tc_unknown')
    assert_contract_error(await person.save(profile_id, 2, _SETTINGS), 409, 'LOGIN_REQUIRED')


async def test_a_memo_stays_out_of_the_audit_and_replay_records(person: Person) -> None:
    """Keep the memo out of the audit record, the change signal and the stored answer."""
    await person.connect()
    assert (await person.create(_ADDED)).status_code == 201
    async with person.sessions() as db:
        rows = [*await db.scalars(select(Audit)), *await db.scalars(select(Change))]
        assert 'private memo' not in str([vars(row) for row in rows])
        stored = await db.execute(text('SELECT result::text FROM request_replay'))
        assert 'private memo' not in str(stored.all())


_REFUSALS = {'WRONG_OWNER': 403, 'NOT_FOUND': 404, 'INVALID_PAYLOAD': 422, 'INVALID_MODEL': 422, 'INVALID_EFFORT': 422}


async def _lose_support(person: Person, change: dict[str, Any], provider: str) -> None:
    """Put the provider or the PC into the state the row describes, after anything it needed was saved."""
    if change.get('enabled') is False:
        assert (await person.switch(provider, 0, enabled=False)).status_code == 204
    if change.get('installed') is False:
        await person.report(lambda body: _provider(body, provider).update(installed=False, version=None, models=[]))
    if change.get('login') is False:
        await person.report(_login_expired(provider))
    if change.get('probeFresh') is False:
        old = _iso(_START - timedelta(seconds=60))
        await person.report(lambda body: _provider(body, provider).update(observed_at=old))
    if change.get('connected') is False:
        person.clock[0] += timedelta(seconds=45)
    async with person.sessions.begin() as db:
        if change.get('compatible') is False:
            (await db.get_one(DaemonRegistration, (person.owner_id, 8))).update_reason = 'capability'
        # Another PC has been approved since the screen was read.
        if change.get('wrong_generation'):
            (await db.get_one(DaemonOwner, person.owner_id)).last_epoch = 9


def _sent_value(change: dict[str, Any], kind: str, value: dict[str, Any]) -> dict[str, Any]:
    if change.get('wrong_shape'):
        return dict(_SETTINGS) if kind == 'custom' else value | {'name': 'x', 'memo': ''}
    differences = (
        ('name_taken', {'name': 'taken'}),
        ('model', {'model': 'gone'}),
        ('effort', {'reasoningEffort': 'xhigh'}),
        ('changed', {'reasoningEffort': 'high'}),
    )
    for name, difference in differences:
        if change.get(name) is (name in {'name_taken', 'changed'}):
            value = value | difference
    return value


async def _foreign_profile(person: Person, kind: str) -> str:
    other = await _other_account(person)
    async with person.sessions() as db:
        query = select(AgentProfile.id).where(AgentProfile.owner_id == other, AgentProfile.kind == kind)
        return str(await db.scalar(query))


async def _send(
    person: Person,
    change: dict[str, Any],
    profile_id: str,
    revision: int,
    value: dict[str, Any],
    *,
    key: str | None,
) -> httpx.Response:
    operation = change.get('operation', 'update')
    if operation == 'archive':
        return await person.archive(profile_id, revision)
    if operation == 'disable':
        return await person.switch(value['provider'], 0, enabled=False)
    if change.get('writer') not in {'daemon', 'author'}:
        return await person.save(profile_id, revision, value, key=key)
    token = person.token if change['writer'] == 'daemon' else 'author-key'
    return await person.client.put(
        f'{_PROFILES}/{profile_id}',
        json={'deviceId': 'D2', 'generation': 8, 'expectedRevision': revision, 'value': value},
        headers=ORIGIN_HEADER | {'Idempotency-Key': 'sent', 'Authorization': f'Bearer {token}'},
    )


def _assert_nothing_new(response: httpx.Response, outcome: str, first: httpx.Response | None) -> None:
    if outcome != 'replay':
        assert_contract_error(response, _REFUSALS.get(outcome, 409), outcome)
        return
    assert first is not None
    assert (response.status_code, response.json()) == (200, first.json())


@pytest.mark.parametrize(('change', 'outcome'), _TABLES['profile_write'])
async def test_personal_settings_writes_follow_the_contract_table(
    person: Person, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], outcome: str
) -> None:
    """Apply, repeat or refuse a write as the table says, keeping nothing of a refused one."""
    operation = change.get('operation', 'update')
    # Only an added profile has a name, and only an added profile can be archived.
    kind = change.get('kind', 'custom' if change.get('name_taken') or operation == 'archive' else 'tc_default')
    value: dict[str, Any] = {'tc_default': _SETTINGS, 'review_default': _REVIEW_SETTINGS, 'custom': _ADDED}[kind]
    provider = value['provider']
    await person.connect()
    if kind == 'custom':
        profile_id, revision = (await person.create(value)).json()['profileId'], 1
    else:
        profile_id, revision = (await person.profile(kind))['profileId'], 0

    first = None
    if change.get('replay'):
        first = await person.save(profile_id, revision, value, key='sent')
        assert first.status_code == 200, first.text
    elif change.get('stale'):
        revision += 1
    if change.get('other_profile_saved'):
        assert (await person.save_default('review_default', _REVIEW_SETTINGS)).status_code == 200
    if change.get('name_taken'):
        assert (await person.create(value | {'name': 'taken'})).status_code == 201
    if change.get('writer') == 'admin_other':
        profile_id = await _foreign_profile(person, kind)
    if operation == 'disable' and change.get('pinned'):

        async def in_use(db: AsyncSession, owner_id: UUID, name: str) -> bool:  # ruff:ignore[unused-async]
            return True

        monkeypatch.setattr(run_provider_use, 'provider_in_use', in_use)
    await _lose_support(person, change, provider)
    value = _sent_value(change, kind, value)
    before = (await person.stored(), await person.recorded())

    key = None if first is None else 'sent'
    response = await _send(person, change, profile_id, revision, value, key=key)

    if outcome in {'saved', 'archived', 'disabled'}:
        assert response.status_code == (200 if outcome == 'saved' else 204), response.text
        return
    _assert_nothing_new(response, outcome, first)
    assert (await person.stored(), await person.recorded()) == before


@pytest.mark.parametrize(
    ('owner', 'store', 'operation', 'target', 'key', 'body', 'outcome'), _TABLES['settings_replay']['next']
)
async def test_a_key_belongs_to_one_settings_request_of_one_account(
    person: Person, owner: str, store: str, operation: str, target: str | None, key: str, body: str, outcome: str
) -> None:
    """Repeat only the same account's same request; other accounts and other kinds of work keep their own keys."""
    assert _TABLES['settings_replay']['first'] == ['A', 'settings', 'update', 'P1', 'K1', 'b1']
    await person.connect()
    profiles = {
        name: (await person.profile(kind))['profileId']
        for name, kind in (('P1', 'tc_default'), ('P2', 'review_default'))
    }
    values = {'b1': _SETTINGS, 'b2': _SETTINGS | {'reasoningEffort': 'high'}}
    first = await person.save(profiles['P1'], 0, values['b1'], key='K1')
    assert first.status_code == 200, first.text

    if store != 'settings':
        async with person.sessions() as db:
            if store == 'round':
                assert await replay.find_round(db, person.owner_id, await replay.round_key(db, key)) is None
            else:
                sent = replay.Request.proposal(person.owner_id, operation, key, {})
                assert await replay.find_proposal(db, sent) is None
        return
    writer = person
    if owner == 'B':
        writer = await _with_pc(
            person.client, person.sessions, await _other_account(person), person.clock, 'other-token'
        )
        await writer.connect()
        profiles['P1'] = (await writer.profile('tc_default'))['profileId']
    before = (await writer.stored(), await writer.recorded())

    if operation == 'create':
        response = await writer.create(_ADDED, key=key)
    elif operation == 'archive':
        response = await writer.archive(profiles[str(target)], 0, key=key)
    elif operation == 'switch_provider':
        response = await writer.switch(str(target), 0, enabled=False, key=key)
    else:
        # A new key makes a new save, which has to name the revision the first one left.
        expected = 1 if (owner, key) == ('A', 'K2') else 0
        response = await writer.save(profiles[str(target)], expected, values[body], key=key)

    if outcome == 'saved':
        assert response.status_code == 200, response.text
        assert (await writer.stored())[2] == before[0][2] + 1
        return
    if outcome == 'replay':
        assert (response.status_code, response.json()) == (200, first.json())
    else:
        assert_contract_error(response, 409, outcome)
    assert (await writer.stored(), await writer.recorded()) == before


@pytest.mark.parametrize(('operation', 'result', 'event', 'subject'), _TABLES['settings_audit'])
async def test_settings_writes_are_audited_as_the_contract_table_says(
    person: Person, monkeypatch: pytest.MonkeyPatch, operation: str, result: str, event: str | None, subject: str | None
) -> None:
    """Record one event about the account for each applied write, and none for a repeat or a refusal."""
    await person.connect()
    profile_id = (await person.profile('tc_default'))['profileId']
    added = (await person.create(_ADDED)).json()['profileId'] if operation == 'archive' else None
    if result == 'replay':
        assert (await person.save(profile_id, 0, _SETTINGS, key='sent')).status_code == 200
    if result == 'PROVIDER_IN_USE':

        async def in_use(db: AsyncSession, owner_id: UUID, name: str) -> bool:  # ruff:ignore[unused-async]
            return True

        monkeypatch.setattr(run_provider_use, 'provider_in_use', in_use)
    async with person.sessions() as db:
        earlier = set(await db.scalars(select(Audit.id)))

    if operation == 'create':
        response = await person.create(_ADDED)
    elif added is not None:
        response = await person.archive(added, 1)
    elif operation == 'switch_provider':
        response = await person.switch('claude', 0, enabled=False)
    else:
        expected = 1 if result == 'STALE_REVISION' else 0
        response = await person.save(profile_id, expected, _SETTINGS, key='sent' if result == 'replay' else None)

    assert response.is_success is (result in {'saved', 'replay'}), response.text
    async with person.sessions() as db:
        records = [row for row in await db.scalars(select(Audit)) if row.id not in earlier]
    assert [(row.event, row.subject_type, row.subject_id) for row in records] == (
        [] if event is None else [(event, subject, person.owner_id)]
    )


@pytest.mark.parametrize(('kind', 'tc', 'review', 'model_roles', 'outcome'), _TABLES['role_candidates'])
async def test_a_role_the_provider_does_not_support_takes_no_candidates(
    person: Person, kind: str, tc: str, review: str, model_roles: list[str], outcome: str
) -> None:
    """Save only a model for a role the provider can serve, and show what each model reports unchanged."""
    daemon_roles = {'tc': 'exec', 'review': 'review'}

    def edit(body: dict[str, Any]) -> None:
        provider = _provider(body, 'claude')
        # A role the CLI says nothing about is unknown; one it refuses while signed in is unsupported.
        provider['roles'] = [
            {'role': daemon_roles[role], 'ready': state == 'ready', 'reason': None if state == 'ready' else 'refused'}
            for role, state in (('tc', tc), ('review', review))
            if state != 'unknown'
        ]
        roles = [daemon_roles[role] for role in model_roles]
        provider['models'] = [{'id': 'only', 'roles': roles, 'efforts': ['low'], 'default_effort': 'low'}]

    await person.connect(edit)
    value = {'provider': 'claude', 'model': 'only', 'reasoningEffort': None}

    if kind == 'custom':
        response = await person.create(value | {'name': 'smoke', 'memo': ''})
    else:
        response = await person.save_default(kind, value)

    if outcome == 'saved':
        assert response.is_success, response.text
    else:
        assert_contract_error(response, 422, outcome)
    assert (await person.view())['providers']['claude']['models'][0]['roles'] == model_roles


async def test_the_view_says_review_is_held_and_a_changed_setting_is_signalled_once(
    person: Person, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Report the deployment's setting with or without a PC, and signal a restart that changed it once."""
    other = await _other_account(person)
    without_pc = await issue_session_headers(person.sessions, other)
    await person.connect()
    assert (await person.view())['reviewHeld'] is True
    signals, _ = await person.recorded()

    monkeypatch.setattr(app.state, 'review_dispatch_enabled', True)
    for _ in range(2):
        await console_environment.sweep_views(person.sessions, review_dispatch_enabled=True)

    assert (await person.recorded())[0] == [*signals, 'daemon.readiness_changed']
    assert (await person.view())['reviewHeld'] is False
    for held in (False, True):
        monkeypatch.setattr(app.state, 'review_dispatch_enabled', not held)
        response = await person.client.get(f'{API}/me/daemon', headers=without_pc)
        _VIEW.validate(response.json())
        assert (response.json()['connection'], response.json()['reviewHeld']) == ('none', held)
