import asyncio
import json

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
import pytest
import yaml

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import select, text

from backend.app.console.model.changes import Change
from backend.app.console.service import environment as console_environment
from backend.app.user.model import DaemonObservation, DaemonOwner, DaemonRegistration, DaemonSession
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import API, ORIGIN, issue_session_headers
from tests.support.daemon_control import WebSocketClient, request_payload

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
    from uuid import UUID

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.fixtures.web import WorkerConsoleApp

pytestmark = pytest.mark.integration

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures'
_EXAMPLE = json.loads((_FIXTURES / 'daemon/session-heartbeat.json').read_text(encoding='utf-8'))
_STEPS = {step['id']: step for step in _EXAMPLE['steps']}
_CONTRACT = yaml.safe_load((_FIXTURES / 'contracts/environment-contract.yaml').read_text(encoding='utf-8'))
_VIEW = Draft202012Validator(
    {'$defs': _CONTRACT['$defs'], '$ref': '#/$defs/ConsoleView'}, format_checker=FormatChecker()
)
_APPROVED = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_TOKEN = 'example-device-token'

type Send = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def _registration(owner_id: UUID, *, epoch: int, token: str, approved_at: datetime) -> DaemonRegistration:
    return DaemonRegistration(
        owner_id=owner_id,
        epoch=epoch,
        device_id='D2',
        device_name='모의 · Desk 2',
        os='macos',
        arch='arm64',
        approved_at=approved_at,
        credential_hash=sha256(token.encode()).digest(),
        credential_expires_at=approved_at + timedelta(days=30),
    )


@pytest.fixture
async def registered(isolated_db: async_sessionmaker[AsyncSession], administrator: UUID) -> UUID:
    """Register the example's PC for the administrator, as an exchange would."""
    async with isolated_db.begin() as db:
        (await db.get_one(DaemonOwner, administrator)).last_epoch = 8
        db.add(_registration(administrator, epoch=8, token=_TOKEN, approved_at=_APPROVED))
    return administrator


@pytest.fixture
def app(worker_console_app: WorkerConsoleApp) -> Generator[FastAPI]:
    """Serve both the console and the PC endpoints from one borrowed app."""
    with worker_console_app.borrow() as borrowed:
        yield borrowed


@pytest.fixture
async def web(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient]:
    """Connect over HTTPS with the test origin."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        yield client


async def _socket(app: FastAPI) -> WebSocketClient:
    socket = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {_TOKEN}'})
    assert isinstance(socket, WebSocketClient), socket
    return socket


async def _request_over(socket: WebSocketClient, payload: dict[str, Any]) -> dict[str, Any]:
    result = await socket.request(payload)
    assert isinstance(result, dict), result
    return result


@asynccontextmanager
async def _control(app: FastAPI, web: httpx.AsyncClient, transport: Literal['https', 'wss']) -> AsyncGenerator[Send]:
    if transport == 'https':

        async def post(payload: dict[str, Any]) -> dict[str, Any]:
            response = await web.post('/v1/control', json=payload, headers={'Authorization': f'Bearer {_TOKEN}'})
            assert response.status_code == 200, response.text
            return response.json()

        yield post
        return
    async with await _socket(app) as socket:
        yield lambda payload: _request_over(socket, payload)


async def _view(web: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    response = await web.get(f'{API}/me/daemon', headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    view = response.json()
    _VIEW.validate(view)
    return view


async def _changes(sessions: async_sessionmaker[AsyncSession]) -> list[tuple[str, int | None, int]]:
    async with sessions() as db:
        rows = await db.scalars(select(Change).where(Change.type.startswith('daemon.')).order_by(Change.seq))
        return [(row.type, row.generation, row.version) for row in rows]


def _request(step_id: str, session_id: str | None = None) -> dict[str, Any]:
    payload = dict(_STEPS[step_id]['request'])
    if session_id is not None:
        payload['session_id'] = session_id
    return payload


def _at(clock: list[datetime], step_id: str) -> None:
    # The example's server answers 200 ms after the PC sends.
    clock[0] = datetime.fromisoformat(_STEPS[step_id]['at']) + timedelta(milliseconds=200)


async def _exchange(send: Send, clock: list[datetime], step_id: str, session_id: str = '') -> str:
    """Send one example step, compare the whole answer and return its session ID."""
    _at(clock, step_id)
    response = await send(_request(step_id, session_id or None))
    session_id = session_id or response['body']['session_id']
    expected = json.loads(json.dumps(_STEPS[step_id]['response']).replace('${session_id}', session_id))
    if _STEPS[step_id]['request']['op'] == 'session.hello':
        # Capabilities are daemon-own example values; the server advertises the capabilities it serves.
        assert response['body']['capabilities'] == ['exec', 'artifacts', 'wake']
        expected['body']['capabilities'] = response['body']['capabilities']
    assert response == expected
    return session_id


@pytest.mark.parametrize('transport', ['https', 'wss'])
async def test_heartbeat_example_is_stored_and_shown(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
    transport: Literal['https', 'wss'],
) -> None:
    """Adopt fresh reports, keep them on replays, late samples and old sequences, and show the adopted one."""
    headers = await issue_session_headers(isolated_db, registered)
    async with _control(app, web, transport) as send:
        session_id = await _exchange(send, clock, 'hello')
        await _exchange(send, clock, 'beat-1', session_id)
        view = await _view(web, headers)
        assert (view['connection'], view['environmentVersion']) == ('connected', '0.1.0+mock')
        assert view['slots']['byProvider'] == {'claude': {'used': 1, 'total': 1}, 'codex': {'used': 0, 'total': 1}}
        assert view['tcExecution'] == {'state': 'blocked', 'reason': 'tc_unset'}

        await _exchange(send, clock, 'beat-review-unavailable', session_id)
        codex = (await _view(web, headers))['providers']['codex']
        assert codex['roles'] == {'tc': 'ready', 'review': 'unsupported'}
        assert [model['id'] for model in codex['models']] == ['mock-exec']

        await _exchange(send, clock, 'beat-login-expired', session_id)
        await _exchange(send, clock, 'beat-login-expired-replayed', session_id)
        codex = (await _view(web, headers))['providers']['codex']
        assert (codex['login'], codex['models']) == ('login_required', [])

        await _exchange(send, clock, 'beat-late', session_id)
        await _exchange(send, clock, 'beat-old-seq', session_id)

        async with isolated_db() as db:
            stored = await db.get_one(DaemonObservation, (registered, 8))
            assert stored.heartbeat_seq == 3
            assert stored.last_seen_at == datetime(2026, 12, 23, 1, 1, 45, 200000, tzinfo=UTC)


@pytest.mark.parametrize(
    ('silence', 'expected'),
    [(44.9, 'connected'), (45, 'unconfirmed'), (89.9, 'unconfirmed'), (90, 'offline')],
)
async def test_silence_moves_the_connection_at_read_time(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
    silence: float,
    expected: str,
) -> None:
    """Compute the connection when the screen reads it, and drop readiness with it."""
    headers = await issue_session_headers(isolated_db, registered)
    async with _control(app, web, 'https') as send:
        session_id = await _exchange(send, clock, 'hello')
        await _exchange(send, clock, 'beat-1', session_id)
    clock[0] += timedelta(seconds=silence)
    view = await _view(web, headers)
    assert view['connection'] == expected
    assert (view['slots'] is not None, 'isolation' in view) == (expected == 'connected', expected == 'connected')


@pytest.mark.parametrize('close_code', [1000, 1001])
async def test_a_normally_closed_websocket_is_offline_until_the_next_heartbeat(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
    close_code: int,
) -> None:
    """Show a PC that said goodbye as offline, and as connected again once it reports over HTTPS."""
    headers = await issue_session_headers(isolated_db, registered)
    async with await _socket(app) as socket:

        async def send_wss(payload: dict[str, Any]) -> dict[str, Any]:
            return await _request_over(socket, payload)

        session_id = await _exchange(send_wss, clock, 'hello')
        await _exchange(send_wss, clock, 'beat-1', session_id)
        assert (await _view(web, headers))['connection'] == 'connected'
        before_close = await _changes(isolated_db)
        clock[0] += timedelta(seconds=1)
        await socket.close(close_code)
    async with isolated_db() as db:
        assert (await db.get_one(DaemonSession, (registered, 8))).closed_at == clock[0]
    assert (await _view(web, headers))['connection'] == 'offline'
    assert await _changes(isolated_db) == [*before_close, ('daemon.readiness_changed', 8, before_close[-1][2] + 1)]
    async with _control(app, web, 'https') as send:
        await _exchange(send, clock, 'beat-review-unavailable', session_id)
    assert (await _view(web, headers))['connection'] == 'connected'


async def test_closing_a_replaced_websocket_leaves_the_current_session_connected(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
) -> None:
    """A delayed close from the old socket leaves the replacement and its view intact."""
    headers = await issue_session_headers(isolated_db, registered)
    async with await _socket(app) as old_socket:
        _at(clock, 'hello')
        old_hello = await _request_over(old_socket, _request('hello'))
        assert old_hello['ok'] is True

        clock[0] += timedelta(seconds=1)
        async with _control(app, web, 'https') as send:
            current_hello = await send(_request('hello') | {'request_id': 'replacement'})
        assert current_hello['ok'] is True
        current_id = current_hello['body']['session_id']
        assert current_id != old_hello['body']['session_id']
        before_close = await _changes(isolated_db)

    async with isolated_db() as db:
        session = await db.get_one(DaemonSession, (registered, 8))
        assert (session.session_id, session.closed_at) == (current_id, None)
    assert (await _view(web, headers))['connection'] == 'connected'
    assert await _changes(isolated_db) == before_close


async def test_an_abnormally_closed_websocket_waits_for_the_silence_limits(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
) -> None:
    """Treat a dropped socket as silence, not as the PC leaving."""
    headers = await issue_session_headers(isolated_db, registered)
    socket = await _socket(app)
    session_id = await _exchange(lambda payload: _request_over(socket, payload), clock, 'hello')
    await _exchange(lambda payload: _request_over(socket, payload), clock, 'beat-1', session_id)
    await socket.drop()
    assert (await _view(web, headers))['connection'] == 'connected'


async def test_each_visible_change_is_signalled_once(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
) -> None:
    """Record a change when the screens would read differently, not for every newer observation."""
    async with _control(app, web, 'https') as send:
        session_id = await _exchange(send, clock, 'hello')
        await _exchange(send, clock, 'beat-1', session_id)
        first = await _changes(isolated_db)
        assert first == [('daemon.readiness_changed', 8, 2), ('daemon.readiness_changed', 8, 3)]

        repeated = _request('beat-1', session_id)
        for sequence in range(2, 6):
            clock[0] += timedelta(seconds=15)
            observed_at = clock[0].isoformat(timespec='milliseconds').replace('+00:00', 'Z')
            body = json.loads(json.dumps(repeated['body']).replace(_STEPS['beat-1']['at'], observed_at))
            answer = await send(
                repeated | {'request_id': f'again-{sequence}', 'body': body | {'heartbeat_seq': sequence}}
            )
            assert answer['body']['accepted'] is True
        assert await _changes(isolated_db) == first
        clock[0] += timedelta(seconds=1)
        changed = _request('beat-login-expired', session_id)
        observed_at = clock[0].isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        body = json.loads(json.dumps(changed['body']).replace(_STEPS['beat-login-expired']['at'], observed_at))
        await send(changed | {'request_id': 'expired-login', 'body': body | {'heartbeat_seq': 6}})
        await console_environment.sweep_views(isolated_db, review_dispatch_enabled=False)
        assert [version for _, _, version in await _changes(isolated_db)] == [2, 3, 4]

    # Silent for 45 s, then 90 s, then long after: two changes made by time alone.
    for silence, latest in ((45, 5), (45, 6), (600, 6)):
        clock[0] += timedelta(seconds=silence)
        # Two server processes sweeping together must not record the same change twice.
        await asyncio.gather(
            console_environment.sweep_views(isolated_db, review_dispatch_enabled=False),
            console_environment.sweep_views(isolated_db, review_dispatch_enabled=False),
        )
        assert [version for _, _, version in await _changes(isolated_db)] == list(range(2, latest + 1))
    async with isolated_db() as db:
        assert (await db.get_one(DaemonOwner, registered)).view_version == 6


async def test_signing_in_again_is_connecting_until_the_first_hello(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
) -> None:
    """Ignore the previous sign-in's recent heartbeat, then count the negotiation itself as connected."""
    headers = await issue_session_headers(isolated_db, registered)
    async with _control(app, web, 'https') as send:
        session_id = await _exchange(send, clock, 'hello')
        await _exchange(send, clock, 'beat-1', session_id)
    heard = (await _view(web, headers))['lastSeenAt']
    async with isolated_db.begin() as db:
        # What exchanging a new sign-in of the same generation leaves behind.
        registration = await db.get_one(DaemonRegistration, (registered, 8))
        registration.credential_hash = sha256(b'next-device-token').digest()
        registration.approved_at = clock[0]
        registration.first_hello_at = None
    view = await _view(web, headers)
    assert (view['connection'], view['lastSeenAt']) == ('unconfirmed', heard)
    assert view['pendingPairing'] == {'kind': 'resume', 'phase': 'connecting'}

    clock[0] += timedelta(seconds=60)
    view = await _view(web, headers)
    assert (view['connection'], view['pendingPairing']) == ('reconnect_required', None)

    hello = request_payload(op='session.hello', body=_STEPS['hello']['request']['body'], request_id='again')
    response = await web.post('/v1/control', json=hello, headers={'Authorization': 'Bearer next-device-token'})
    assert response.json()['ok'] is True
    assert (await _view(web, headers))['connection'] == 'connected'


async def test_a_negotiation_alone_connects_without_making_old_observations_current(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
) -> None:
    """Show a PC switched on again as connected while nothing about its readiness is known yet."""
    headers = await issue_session_headers(isolated_db, registered)
    async with _control(app, web, 'wss') as send:
        session_id = await _exchange(send, clock, 'hello')
        await _exchange(send, clock, 'beat-1', session_id)
    clock[0] += timedelta(hours=1)
    assert (await _view(web, headers))['connection'] == 'offline'

    async with _control(app, web, 'https') as send:
        answer = await send(_request('hello') | {'request_id': 'switched-on'})
        assert answer['ok'] is True
    view = await _view(web, headers)
    assert (view['connection'], view['slots']) == ('connected', None)
    assert view['isolation'] == {'state': 'unknown', 'reason': None}
    assert view['tcExecution'] == {'state': 'blocked', 'reason': 'isolation_unknown'}
    assert {provider['installation'] for provider in view['providers'].values()} == {'unknown'}
    assert datetime.fromisoformat(view['lastSeenAt']) == clock[0]
    for silence, expected in ((45, 'unconfirmed'), (45, 'offline')):
        clock[0] += timedelta(seconds=silence)
        assert (await _view(web, headers))['connection'] == expected


async def test_renegotiating_does_not_forgive_a_clock_running_ahead(
    app: FastAPI,
    web: httpx.AsyncClient,
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
) -> None:
    """Judge the clock difference against when the heartbeat arrived, not against a later negotiation."""
    headers = await issue_session_headers(isolated_db, registered)
    async with _control(app, web, 'https') as send:
        session_id = await _exchange(send, clock, 'hello')
        _at(clock, 'beat-1')
        clock[0] -= timedelta(seconds=10)
        answer = await send(_request('beat-1', session_id))
        assert answer['body']['accepted'] is True
        clock[0] += timedelta(seconds=30)
        await send(_request('hello') | {'request_id': 'again'})
    view = await _view(web, headers)
    assert (view['connection'], view['isolation']['state'], view['slots']) == ('connected', 'unknown', None)


async def test_a_report_must_name_the_provider_version_even_when_unknown(
    app: FastAPI,
    web: httpx.AsyncClient,
    registered: UUID,
    clock: list[datetime],
) -> None:
    """Accept a null version and refuse a report that leaves the key out."""
    async with _control(app, web, 'https') as send:
        session_id = await _exchange(send, clock, 'hello')
        _at(clock, 'beat-1')
        request = _request('beat-1', session_id)
        body = json.loads(json.dumps(request['body']))
        del body['providers'][0]['version']
        refused = await send(request | {'body': body})
        assert refused['error']['code'] == 'invalid_request'
        body['providers'][0]['version'] = None
        accepted = await send(request | {'request_id': 'null-version', 'body': body})
        assert accepted['ok'] is True


@pytest.mark.parametrize('ended', ['retired', 'expired'])
async def test_closing_does_not_touch_a_registration_that_ended_while_it_waited(
    isolated_db: async_sessionmaker[AsyncSession],
    registered: UUID,
    clock: list[datetime],
    ended: str,
) -> None:
    """Recheck the credential after the owner lock, so a login or replacement that won the lock is respected."""
    async with isolated_db.begin() as db:
        db.add(
            DaemonSession(
                owner_id=registered,
                epoch=8,
                session_id='served',
                daemon_version='0.1.0',
                capabilities=['exec'],
                compatible=True,
                started_at=_APPROVED,
            )
        )

    async def close() -> UUID | None:
        async with isolated_db.begin() as db:
            return await user_daemon.close_control_session(db, token=_TOKEN, session_id='served')

    async with isolated_db.begin() as holder:
        await holder.get_one(DaemonOwner, registered, with_for_update=True)
        closing = asyncio.create_task(close())
        await _until_waiting_for_a_lock(isolated_db)
        registration = await holder.get_one(DaemonRegistration, (registered, 8))
        if ended == 'retired':
            registration.retired_at = clock[0]
            registration.retire_reason = 'replaced'
        else:
            registration.credential_expires_at = clock[0]
    assert await asyncio.wait_for(closing, timeout=5) is None
    async with isolated_db() as db:
        assert (await db.get_one(DaemonSession, (registered, 8))).closed_at is None


async def _until_waiting_for_a_lock(sessions: async_sessionmaker[AsyncSession]) -> None:
    query = text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with asyncio.timeout(5):
        while True:
            async with sessions() as db:
                if await db.scalar(query):
                    return
            await asyncio.sleep(0.02)
