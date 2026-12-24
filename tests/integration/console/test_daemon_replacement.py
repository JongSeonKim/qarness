"""Replacing a PC, disconnecting it and disabling its owner's account."""

import asyncio

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from operator import itemgetter
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import func, select, text

from backend.app.console.model.changes import Change
from backend.app.console.service import user_access
from backend.app.execution.service import device_work as execution_work
from backend.app.review.service import device_work as review_work
from backend.app.system.model import Audit
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.model import Account, DaemonPairing, DaemonRegistration, ProviderPolicy, WebSession
from backend.app.user.service import add_human
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service.sessions import SessionIdentity
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers
from tests.support.daemon_control import request_payload
from tests.support.daemon_pairing import (
    authorize,
    device_form,
    device_token_form,
    prepare_payload,
    read_cookie,
    token_form,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Mapping

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_HELLO = {
    'daemon_version': '0.1.0+mock',
    'capabilities': ['exec'],
    'isolation': {'mode': 'process', 'ready': True, 'reason': None},
    'providers': [],
    'observed_at': '2026-12-23T01:00:00.000Z',
}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Freeze the service clock the PC and console requests share."""
    now = [_START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


@dataclass
class Request:
    """A connection request the person has approved but the PC has not exchanged."""

    pairing_id: str
    device_id: str
    form: dict[str, str]
    prompt: dict[str, Any]


@dataclass
class Pc:
    device_id: str
    token: str
    epoch: int
    controller_id: str
    account_ref: str
    pairing_id: str
    session_id: str = field(default='')


class Owner:
    """One signed-in person and the PCs that ask to connect to their account."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        sessions: async_sessionmaker[AsyncSession],
        owner_id: UUID,
        clock: list[datetime],
    ) -> None:
        self.client = client
        self.sessions = sessions
        self.owner_id = owner_id
        self.clock = clock
        self.headers: dict[str, str] = {}

    async def sign_in(self) -> None:
        self.headers = await issue_session_headers(self.sessions, self.owner_id)

    async def prepare(
        self, device_id: str, intent: str, *, login_method: str = 'browser', resumes: Pc | None = None
    ) -> str:
        # Time moves forward, and an approval still open stays within the minute its code lives.
        self.clock[0] += timedelta(seconds=1)
        payload = prepare_payload(
            observed_at=self.clock[0], device_id=device_id, intent=intent, login_method=login_method
        )
        if resumes is not None:
            payload['known_registration'] = {
                'controller_id': resumes.controller_id,
                'account_ref': resumes.account_ref,
                'device_epoch': resumes.epoch,
            }
        response = await self.client.post('/v1/registrations/prepare', json=payload)
        assert response.status_code == 201, response.text
        return response.json()['registration_request_id']

    async def pairing(self, pairing_id: str) -> dict[str, Any]:
        response = await self.client.get(f'{API}/daemon/pairings/{pairing_id}', headers=read_cookie(self.headers))
        assert response.status_code == 200, response.text
        return response.json()

    async def approve(self, device_id: str, intent: str, *, resumes: Pc | None = None) -> Request:
        pairing_id = await self.prepare(device_id, intent, resumes=resumes)
        assert (await authorize(self.client, pairing_id)).status_code == 303
        return await self.confirm(pairing_id, device_id)

    async def confirm(self, pairing_id: str, device_id: str) -> Request:
        prompt = await self.pairing(pairing_id)
        approved = await self.client.post(
            f'{API}/daemon/pairings/{pairing_id}/approve',
            headers=self.headers,
            json={'expectedGeneration': prompt['generation']},
        )
        assert approved.status_code == 200, approved.text
        return Request(pairing_id, device_id, token_form(approved.json()['callback']['fields']['code']), prompt)

    async def token(self, request: Request) -> httpx.Response:
        return await self.client.post('/v1/auth/token', data=request.form)

    async def exchange(self, request: Request) -> Pc:
        response = await self.token(request)
        assert response.status_code == 200, response.text
        issued = response.json()
        return Pc(
            device_id=request.device_id,
            token=issued['access_token'],
            epoch=issued['device_epoch'],
            controller_id=issued['controller_id'],
            account_ref=issued['account_ref'],
            pairing_id=request.pairing_id,
        )

    async def connect(self, device_id: str, intent: str = 'register') -> Pc:
        return await self.exchange(await self.approve(device_id, intent))

    async def send(self, pc: Pc, op: str, body: Mapping[str, object]) -> dict[str, Any]:
        payload = request_payload(
            op=op,
            body=dict(body),
            request_id=str(uuid4()),
            device_id=pc.device_id,
            device_epoch=pc.epoch,
            session_id=pc.session_id if op != 'session.hello' else None,
        )
        response = await self.client.post('/v1/control', json=payload, headers={'Authorization': f'Bearer {pc.token}'})
        assert response.status_code == 200, response.text
        return response.json()

    async def hello(self, pc: Pc) -> None:
        answer = await self.send(pc, 'session.hello', _HELLO)
        assert answer['ok'] is True, answer
        pc.session_id = answer['body']['session_id']

    async def assert_stale(self, pc: Pc) -> None:
        stored = await self.registrations()
        for op, body in (('session.hello', _HELLO), ('tasks.claim', {'limit': 1, 'held_task_ids': [], 'held': []})):
            answer = await self.send(pc, op, body)
            assert answer['error'] == {'code': 'stale_epoch', 'retryable': False}
        assert await self.registrations() == stored

    async def view(self) -> dict[str, Any]:
        response = await self.client.get(f'{API}/me/daemon', headers=self.headers)
        assert response.status_code == 200, response.text
        return response.json()

    async def revoke(self, device_id: str, generation: int, *, headers: dict[str, str] | None = None) -> httpx.Response:
        return await self.client.post(
            f'{API}/me/daemon/revoke',
            headers=self.headers if headers is None else headers,
            json={'deviceId': device_id, 'expectedGeneration': generation},
        )

    async def registrations(self) -> list[tuple[int, str, str | None, datetime | None]]:
        async with self.sessions() as db:
            rows = await db.scalars(
                select(DaemonRegistration)
                .where(DaemonRegistration.owner_id == self.owner_id)
                .order_by(DaemonRegistration.epoch)
            )
            return [(row.epoch, row.device_id, row.retire_reason, row.first_hello_at) for row in rows]

    async def retirements(self) -> list[tuple[int, str, str | None]]:
        return [(epoch, device, reason) for epoch, device, reason, _ in await self.registrations()]

    async def audits(self) -> list[tuple[str, UUID | None]]:
        async with self.sessions() as db:
            rows = await db.scalars(select(Audit).where(Audit.event.like('daemon_%')).order_by(Audit.at))
            return [(row.event, row.subject_id) for row in rows]

    async def signals(self) -> int:
        async with self.sessions() as db:
            count = await db.scalar(
                select(func.count())
                .select_from(Change)
                .where(Change.id == self.owner_id, Change.type == 'daemon.readiness_changed')
            )
            return count or 0

    def subject(self, device_id: str) -> UUID:
        return daemon_domain.device_subject_id(self.owner_id, device_id)


@pytest.fixture
async def owner(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], clock: list[datetime]
) -> AsyncGenerator[Owner]:
    """Sign the first administrator in as the person whose PCs connect."""
    async with client_for_console() as client:
        person = Owner(client, isolated_db, administrator, clock)
        await person.sign_in()
        yield person


async def test_replacement_takes_effect_only_when_the_new_pc_exchanges(owner: Owner) -> None:
    """Keep the old PC until the exchange, then end its generation in the same commit that starts the next."""
    first = await owner.connect('D2')
    await owner.hello(first)
    request = await owner.approve('D3', 'replace')
    prompt = request.prompt
    assert (prompt['kind'], prompt['replaces'], prompt['previousDevice']['deviceId']) == (
        'replacement',
        'other_device',
        'D2',
    )
    assert (await owner.pairing(request.pairing_id))['replaces'] == 'other_device'
    refused = await owner.client.post('/v1/auth/token', data=request.form | {'code_verifier': 'x' * 43})
    assert refused.json() == {'error': 'invalid_grant'}
    assert await owner.retirements() == [(1, 'D2', None)]
    await owner.hello(first)
    signals = await owner.signals()

    second = await owner.exchange(request)

    assert second.epoch == 2
    assert await owner.retirements() == [(1, 'D2', 'replaced'), (2, 'D3', None)]
    assert await owner.audits() == [
        ('daemon_approved', owner.subject('D2')),
        ('daemon_replaced', owner.subject('D3')),
    ]
    assert await owner.signals() == signals + 1
    await owner.assert_stale(first)
    assert (await owner.pairing(first.pairing_id))['phase'] == 'disconnected'
    # The exchange retired the previous registration, and what the screen says it replaced stays.
    assert (await owner.pairing(request.pairing_id))['replaces'] == 'other_device'

    back = await owner.connect('D2', 'replace')
    assert back.epoch == 3
    assert await owner.retirements() == [(1, 'D2', 'replaced'), (2, 'D3', 'replaced'), (3, 'D2', None)]
    await owner.assert_stale(second)


@pytest.mark.parametrize('elapsed', [timedelta(), timedelta(seconds=-1)], ids=['same-instant', 'clock-went-back'])
@pytest.mark.parametrize(('device_id', 'replaces'), [('D3', 'other_device'), ('D2', 'same_device')])
async def test_exchange_keeps_what_the_approval_replaces(
    owner: Owner, device_id: str, replaces: str, elapsed: timedelta
) -> None:
    """An exchange that reads no later than its approval still replaced a PC that was connected."""
    await owner.connect('D2')
    request = await owner.approve(device_id, 'replace')
    assert (await owner.pairing(request.pairing_id))['replaces'] == replaces
    owner.clock[0] += elapsed

    await owner.exchange(request)

    assert (await owner.pairing(request.pairing_id))['replaces'] == replaces


_RULES = [
    'execution.stop_started',
    'execution.release_started_occupancy',
    'execution.hand_over_unstarted',
    'review.stop_started',
    'review.hand_over_unstarted',
]


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Stand in for the execution and review services that later own the assigned work."""
    calls: list[tuple[str, int]] = []
    for name, service in (('execution', execution_work), ('review', review_work)):
        pending, stopped = ((2, 1), {1: 2}) if name == 'execution' else ((1, 2), {1: 1})

        async def pending_work(  # ruff:ignore[unused-async]
            _db: object, _owner: UUID, *, value: tuple[int, int] = pending
        ) -> tuple[int, int]:
            return value

        async def stopped_by_generation(  # ruff:ignore[unused-async]
            _db: object, _owner: UUID, *, value: dict[int, int] = stopped
        ) -> dict[int, int]:
            return value

        monkeypatch.setattr(service, 'pending_work', pending_work)
        monkeypatch.setattr(service, 'stopped_by_generation', stopped_by_generation)
    for rule in _RULES:
        service_name, function = rule.split('.')

        async def called(  # ruff:ignore[unused-async]
            _db: object, _owner: UUID, *, generation: int, now: datetime, rule: str = rule
        ) -> None:
            calls.append((rule, generation))

        monkeypatch.setattr(execution_work if service_name == 'execution' else review_work, function, called)
    return calls


_counts = itemgetter('running', 'waiting', 'reviewing', 'waitingReview')


async def test_each_work_rule_runs_once_when_a_generation_is_replaced(
    owner: Owner, work: list[tuple[str, int]]
) -> None:
    """A first registration and a sign-in again leave work alone; a replacement applies every rule once."""
    first = await owner.connect('D2')
    resume = await owner.approve('D2', 'resume', resumes=first)
    assert _counts(resume.prompt) == (0, 0, 0, 0)
    await owner.exchange(resume)
    assert work == []

    request = await owner.approve('D3', 'replace')
    assert _counts(request.prompt) == (2, 1, 1, 2)
    assert work == []
    await owner.exchange(request)

    assert work == [(rule, 2) for rule in _RULES]
    history = {row['generation']: row for row in (await owner.view())['history']}
    assert (history[1]['stoppedTc'], history[1]['stoppedReview']) == (2, 1)
    assert (history[2]['stoppedTc'], history[2]['stoppedReview']) == (0, 0)


async def test_failed_work_cleanup_leaves_the_previous_pc_in_place(
    owner: Owner, work: list[tuple[str, int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Commit the new registration and the cleanup together or not at all."""
    first = await owner.connect('D2')
    request = await owner.approve('D3', 'replace')
    signals = await owner.signals()

    async def broken(*_args: object, **_kwargs: object) -> None:  # ruff:ignore[unused-async]
        raise RuntimeError('injected')

    monkeypatch.setattr(review_work, 'hand_over_unstarted', broken)
    with pytest.raises(RuntimeError, match='injected'):
        await owner.token(request)

    assert await owner.retirements() == [(1, 'D2', None)]
    assert await owner.audits() == [('daemon_approved', owner.subject('D2'))]
    assert await owner.signals() == signals
    assert (await owner.pairing(request.pairing_id))['phase'] == 'approved'
    await owner.hello(first)


@pytest.mark.parametrize(
    ('device_id', 'disconnect', 'replaces'),
    [('D3', False, 'other_device'), ('D2', False, 'same_device'), ('D3', True, 'disconnected')],
)
async def test_every_replacement_shows_the_work_it_would_end(
    owner: Owner, work: list[tuple[str, int]], device_id: str, *, disconnect: bool, replaces: str
) -> None:
    """Name what is replaced and count the work in all three cases, before and after the exchange."""
    await owner.connect('D2')
    if disconnect:
        assert (await owner.revoke('D2', 1)).status_code == 204

    request = await owner.approve(device_id, 'replace')

    assert request.prompt['replaces'] == replaces
    assert _counts(request.prompt) == (2, 1, 1, 2)
    await owner.exchange(request)
    assert (await owner.pairing(request.pairing_id))['replaces'] == replaces
    assert work == [(rule, 2) for rule in _RULES]


async def test_disconnect_ends_the_generation_and_closes_only_approved_new_registrations(owner: Owner) -> None:
    """Block the PC at once, record it once, and leave a resume to learn that its registration is gone."""
    pc = await owner.connect('D2')
    await owner.hello(pc)
    replacing = await owner.approve('D3', 'replace')
    resuming = await owner.approve('D2', 'resume', resumes=pc)
    unapproved = await owner.prepare('D4', 'replace')
    assert (await authorize(owner.client, unapproved)).status_code == 303
    signals = await owner.signals()

    assert (await owner.revoke('D2', 1)).status_code == 204

    view = await owner.view()
    assert (view['connection'], view['generation']) == ('disconnected', 1)
    assert [row['canDisconnect'] for row in view['history']] == [False]
    assert view['history'][0]['revokedAt'] is not None
    assert await owner.retirements() == [(1, 'D2', 'revoked')]
    assert await owner.audits() == [
        ('daemon_approved', owner.subject('D2')),
        ('daemon_revoked', owner.subject('D2')),
    ]
    assert await owner.signals() == signals + 1
    await owner.assert_stale(pc)

    assert (await owner.revoke('D2', 1)).status_code == 204
    assert len(await owner.audits()) == 2
    assert await owner.signals() == signals + 1

    closed = await owner.pairing(replacing.pairing_id)
    assert (closed['phase'], closed['reason']) == ('failed', 'changed')
    assert (await owner.token(replacing)).json() == {'error': 'invalid_grant'}
    assert (await owner.token(resuming)).json() == {'error': 'revoked'}

    late = await owner.confirm(unapproved, 'D4')
    assert late.prompt['replaces'] == 'disconnected'
    assert (await owner.exchange(late)).epoch == 2
    assert_contract_error(await owner.revoke('D2', 1), 409, 'STALE_GENERATION')
    assert await owner.retirements() == [(1, 'D2', 'revoked'), (2, 'D4', None)]


async def test_disconnect_leaves_an_expired_approval_expired(owner: Owner) -> None:
    """An approval that already ran out is not reported as changed by the disconnect."""
    await owner.connect('D2')
    request = await owner.approve('D3', 'replace')
    owner.clock[0] += timedelta(seconds=61)

    assert (await owner.revoke('D2', 1)).status_code == 204

    closed = await owner.pairing(request.pairing_id)
    assert (closed['phase'], closed['reason']) == ('failed', 'expired')
    assert (await owner.token(request)).json() == {'error': 'invalid_grant'}
    closed = await owner.pairing(request.pairing_id)
    assert (closed['phase'], closed['reason']) == ('failed', 'expired')


async def test_disconnect_is_only_for_the_owners_current_pc(
    owner: Owner, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Refuse another generation, device, person or kind of credential without touching the registration."""
    assert_contract_error(await owner.revoke('D2', 1), 409, 'STALE_GENERATION')
    pc = await owner.connect('D2')
    assert_contract_error(await owner.revoke('D2', 2), 409, 'STALE_GENERATION')
    assert_contract_error(await owner.revoke('D3', 1), 409, 'STALE_GENERATION')
    async with isolated_db.begin() as db:
        member = await add_human(db, email='other-pc@example.org', hashed_password='fixture', role='user')
    other = await issue_session_headers(isolated_db, member)
    assert_contract_error(await owner.revoke('D2', 1, headers=other), 409, 'STALE_GENERATION')
    assert_contract_error(
        await owner.revoke('D2', 1, headers={'Authorization': f'Bearer {pc.token}'}), 403, 'WRONG_OWNER'
    )
    assert_contract_error(await owner.revoke('D2', 0), 422, 'INVALID_PAYLOAD')

    assert await owner.retirements() == [(1, 'D2', None)]
    assert [event for event, _ in await owner.audits()] == ['daemon_approved']


async def _disable(sessions: async_sessionmaker[AsyncSession], admin_id: UUID, target: UUID) -> UUID:
    await issue_session_headers(sessions, admin_id)
    async with sessions() as db:
        session_id = (await db.scalars(select(WebSession.id).where(WebSession.account_id == admin_id))).first()
    assert session_id is not None
    event = uuid4()
    await user_access.disable_user(
        SessionIdentity(admin_id, session_id), sessions, target, event, review_dispatch_enabled=True
    )
    return event


async def _reactivate(person: Owner) -> None:
    async with person.sessions.begin() as db:
        (await db.get_one(Account, person.owner_id)).status = 'active'
    await person.sign_in()


@pytest.fixture
async def member(owner: Owner, clock: list[datetime]) -> Owner:
    """Sign in a second person whose account can be disabled."""
    async with owner.sessions.begin() as db:
        member_id = await add_human(db, email='disabled-pc@example.org', hashed_password='fixture', role='user')
    person = Owner(owner.client, owner.sessions, member_id, clock)
    await person.sign_in()
    return person


async def test_disabling_an_account_ends_its_pc_and_open_requests(owner: Owner, member: Owner) -> None:
    """Record both events as one act, and never bring the registration or an approval back."""
    pc = await member.connect('D2')
    await member.hello(pc)
    resuming = await member.approve('D2', 'resume', resumes=pc)
    bound = await member.prepare('D3', 'replace', login_method='device_code')
    issued = (await member.client.post('/v1/auth/device', data=device_form(bound))).json()
    entered = await member.client.post(
        f'{API}/daemon/device-code', headers=member.headers, json={'userCode': issued['user_code']}
    )
    assert entered.status_code == 200, entered.text
    signals = await member.signals()

    event = await _disable(member.sessions, owner.owner_id, member.owner_id)

    assert await member.retirements() == [(1, 'D2', 'account_disabled')]
    assert await member.signals() == signals + 1
    async with member.sessions() as db:
        rows = list(await db.scalars(select(Audit).where(Audit.request_id == event).order_by(Audit.event)))
        assert [(row.event, row.subject_type, row.subject_id) for row in rows] == [
            ('account_disabled', 'user', member.owner_id),
            ('daemon_revoked', 'device', member.subject('D2')),
        ]
        assert len({(row.actor_id, row.source, row.at) for row in rows}) == 1
        for pairing_id in (resuming.pairing_id, bound):
            pairing = await db.get_one(DaemonPairing, UUID(pairing_id))
            assert (pairing.state, pairing.fail_reason) == ('failed', 'changed')
        assert (await db.get_one(DaemonPairing, UUID(pc.pairing_id))).state == 'completed'
    await member.assert_stale(pc)
    assert (await member.token(resuming)).json() == {'error': 'access_denied'}
    polled = await member.client.post('/v1/auth/token', data=device_token_form(issued['device_code']))
    assert polled.json() == {'error': 'access_denied'}

    await _reactivate(member)
    assert await member.retirements() == [(1, 'D2', 'account_disabled')]
    assert (await member.pairing(pc.pairing_id))['phase'] == 'disconnected'
    await member.assert_stale(pc)
    again = await member.connect('D2')
    assert again.epoch == 2
    assert await member.retirements() == [(1, 'D2', 'account_disabled'), (2, 'D2', None)]


async def test_disabling_an_account_after_a_disconnect_records_no_second_pc_event(owner: Owner, member: Owner) -> None:
    """A PC already disconnected keeps its reason, and only the account is recorded as ending."""
    await member.connect('D2')
    assert (await member.revoke('D2', 1)).status_code == 204

    event = await _disable(member.sessions, owner.owner_id, member.owner_id)

    assert await member.retirements() == [(1, 'D2', 'revoked')]
    async with member.sessions() as db:
        events = list(await db.scalars(select(Audit.event).where(Audit.request_id == event)))
        revoked = await db.scalar(select(func.count()).select_from(Audit).where(Audit.event == 'daemon_revoked'))
    assert events == ['account_disabled']
    assert revoked == 1


async def test_disabling_an_account_without_a_pc_records_one_event(owner: Owner, member: Owner) -> None:
    """Close the approved request, which stays closed even within its deadline after reactivation."""
    request = await member.approve('D2', 'register')

    event = await _disable(member.sessions, owner.owner_id, member.owner_id)

    async with member.sessions() as db:
        events = list(await db.scalars(select(Audit.event).where(Audit.request_id == event)))
    assert events == ['account_disabled']
    await _reactivate(member)
    assert (await member.token(request)).json() == {'error': 'invalid_grant'}
    assert await member.registrations() == []


@asynccontextmanager
async def _queued_behind_lock(
    sessions: async_sessionmaker[AsyncSession], statement: str, owner_id: UUID
) -> AsyncGenerator[list[asyncio.Task[Any]]]:
    """Hold a row lock while the body queues requests behind it, then let them run."""
    tasks: list[asyncio.Task[Any]] = []
    async with asyncio.timeout(20):
        async with sessions.begin() as db:
            await db.execute(text(statement), {'owner': owner_id})
            yield tasks
        await asyncio.gather(*tasks)


async def _wait_until_blocked(sessions: async_sessionmaker[AsyncSession], count: int) -> None:
    query = text(
        "select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'"
    )
    while True:
        async with sessions() as db:
            if await db.scalar(query) >= count:
                return
        await asyncio.sleep(0.01)


_ACCOUNT_LOCK = 'select id from account where id = :owner for update'
_OWNER_LOCK = 'select owner_id from daemon_owner where owner_id = :owner for update'


@pytest.mark.parametrize('revoke_first', [True, False])
async def test_disconnect_and_replacement_exchange_cannot_both_apply(owner: Owner, *, revoke_first: bool) -> None:
    """Whichever commits first decides, and at most one registration is ever active."""
    await owner.connect('D2')
    request = await owner.approve('D3', 'replace')
    steps = [lambda: owner.revoke('D2', 1), lambda: owner.token(request)]
    if not revoke_first:
        steps.reverse()

    async with _queued_behind_lock(owner.sessions, _ACCOUNT_LOCK, owner.owner_id) as tasks:
        for count, step in enumerate(steps, start=1):
            tasks.append(asyncio.create_task(step()))
            await _wait_until_blocked(owner.sessions, count)

    statuses = [task.result().status_code for task in tasks]
    if revoke_first:
        assert statuses == [204, 400]
        assert await owner.retirements() == [(1, 'D2', 'revoked')]
    else:
        assert statuses == [200, 409]
        assert await owner.retirements() == [(1, 'D2', 'replaced'), (2, 'D3', None)]


async def test_two_approved_replacements_leave_one_registration(owner: Owner) -> None:
    """The later exchange is refused once the earlier one moved the generation."""
    await owner.connect('D2')
    requests = [await owner.approve('D3', 'replace'), await owner.approve('D4', 'replace')]

    async with _queued_behind_lock(owner.sessions, _ACCOUNT_LOCK, owner.owner_id) as tasks:
        for count, request in enumerate(requests, start=1):
            tasks.append(asyncio.create_task(owner.token(request)))
            await _wait_until_blocked(owner.sessions, count)

    assert [task.result().status_code for task in tasks] == [200, 400]
    assert tasks[1].result().json() == {'error': 'invalid_grant'}
    assert await owner.retirements() == [(1, 'D2', 'replaced'), (2, 'D3', None)]


@pytest.mark.parametrize('revoke_first', [True, False])
async def test_disconnect_and_a_setting_save_serialize(owner: Owner, *, revoke_first: bool) -> None:
    """A save that waited for the disconnect writes nothing."""
    pc = await owner.connect('D2')
    await owner.hello(pc)

    def save() -> Any:
        return owner.client.put(
            f'{API}/me/daemon/providers/codex',
            headers=owner.headers | {'Idempotency-Key': str(uuid4())},
            json={'deviceId': 'D2', 'generation': 1, 'expectedRevision': 0, 'enabled': False},
        )

    steps = [lambda: owner.revoke('D2', 1), save]
    if not revoke_first:
        steps.reverse()

    async with _queued_behind_lock(owner.sessions, _ACCOUNT_LOCK, owner.owner_id) as tasks:
        for count, step in enumerate(steps, start=1):
            tasks.append(asyncio.create_task(step()))
            await _wait_until_blocked(owner.sessions, count)

    async with owner.sessions() as db:
        saved = await db.scalar(select(func.count()).select_from(ProviderPolicy))
    if revoke_first:
        assert_contract_error(tasks[1].result(), 409, 'NOT_CONNECTED')
        assert saved == 0
    else:
        assert [task.result().status_code for task in tasks] == [204, 204]
        assert saved == 1
    assert await owner.retirements() == [(1, 'D2', 'revoked')]


@pytest.mark.parametrize('control_first', [True, False], ids=['control-first', 'ending-first'])
@pytest.mark.parametrize('ending', ['revoke', 'replace'])
@pytest.mark.parametrize('op', ['session.hello', 'session.heartbeat'])
async def test_ending_a_generation_does_not_deadlock_with_a_waiting_negotiation_or_heartbeat(
    owner: Owner, op: str, ending: str, *, control_first: bool
) -> None:
    """A negotiation locks the account, as a disconnect and an exchange do; a heartbeat locks only the owner row."""
    pc = await owner.connect('D2')
    await owner.hello(pc)
    request = await owner.approve('D3', 'replace') if ending == 'replace' else None
    observed_at = owner.clock[0].strftime('%Y-%m-%dT%H:%M:%S.000Z')
    beat = {
        'heartbeat_seq': 1,
        'observed_at': observed_at,
        'isolation': {'mode': 'process', 'ready': True, 'reason': None},
        'isolation_observed_at': observed_at,
        'providers': [],
        'capacity': {'pc': {'used': 0, 'limit': 2}, 'providers': []},
    }

    def control() -> Any:
        return owner.send(pc, op, _HELLO if op == 'session.hello' else beat)

    def end() -> Any:
        return owner.revoke('D2', 1) if request is None else owner.token(request)

    steps = [control, end] if control_first else [end, control]
    async with _queued_behind_lock(owner.sessions, _OWNER_LOCK, owner.owner_id) as tasks:
        for count, step in enumerate(steps, start=1):
            tasks.append(asyncio.create_task(step()))
            await _wait_until_blocked(owner.sessions, count)

    results = [task.result() for task in tasks]
    answer, ended = results if control_first else results[::-1]
    if control_first:
        assert answer['ok'] is True, answer
    else:
        assert answer['error'] == {'code': 'stale_epoch', 'retryable': False}
    assert ended.status_code == (204 if request is None else 200), ended.text
    assert (await owner.registrations())[0][2] == ('revoked' if request is None else 'replaced')
    await owner.assert_stale(pc)
