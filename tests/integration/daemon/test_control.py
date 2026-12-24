import asyncio
import json

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import httpx
import pytest

from sqlalchemy import select

from backend.app.system.model import Audit
from backend.app.user.model import (
    DaemonObservation,
    DaemonOwner,
    DaemonPairing,
    DaemonRegistration,
    DaemonSession,
)
from backend.app.user.service import daemon as user_daemon
from tests.support.console_accounts import API, ORIGIN, client_for_console, issue_session_headers
from tests.support.daemon_control import WebSocketClient, WebSocketRejected, request_payload

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.fixtures.web import WorkerConsoleApp

pytestmark = pytest.mark.integration

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures/daemon'
_START = datetime(2026, 12, 23, 1, 0, 0, tzinfo=UTC)
_TOKEN = 'example-device-token'
_EXPIRES = datetime(2027, 1, 22, 1, 0, 21, tzinfo=UTC)


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / name).read_text(encoding='utf-8'))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """Patch the daemon service clock to a mutable test time."""
    now = [_START]
    monkeypatch.setattr(user_daemon, 'now_utc', lambda: now[0])
    return now


async def _seed_registration(
    sessions: async_sessionmaker[AsyncSession],
    owner_id: UUID,
    *,
    token: str = _TOKEN,
    epoch: int = 8,
    expires_at: datetime = _EXPIRES,
) -> None:
    async with sessions.begin() as db:
        owner = await db.get_one(DaemonOwner, owner_id)
        owner.last_epoch = max(owner.last_epoch, epoch)
        db.add(
            DaemonRegistration(
                owner_id=owner_id,
                epoch=epoch,
                device_id='D2',
                device_name='모의 · Desk 2',
                os='macos',
                arch='arm64',
                approved_at=_START,
                credential_hash=sha256(token.encode()).digest(),
                credential_expires_at=expires_at,
            )
        )


@asynccontextmanager
async def _control(
    worker_console_app: WorkerConsoleApp,
    transport: Literal['https', 'wss'],
    token: str,
) -> Any:
    with worker_console_app.borrow() as app:
        if transport == 'https':
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
                yield _HttpControl(client, token)
        else:
            ws = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {token}'})
            assert isinstance(ws, WebSocketClient), ws
            async with ws:
                yield _WsControl(ws)


class _HttpControl:
    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self.client = client
        self.token = token

    async def send(self, payload: dict[str, object]) -> tuple[int, dict[str, Any]]:
        response = await self.client.post(
            '/v1/control',
            json=payload,
            headers={'Authorization': f'Bearer {self.token}'},
        )
        return response.status_code, response.json()

    async def raw(self, body: bytes, *, token: str | None = None) -> httpx.Response:
        headers = {'Content-Type': 'application/json'}
        if token is not None:
            headers['Authorization'] = f'Bearer {token}'
        return await self.client.post('/v1/control', content=body, headers=headers)

    async def frame(self, text: str) -> Any:
        raise NotImplementedError


class _WsControl:
    def __init__(self, ws: WebSocketClient) -> None:
        self.ws = ws

    async def send(self, payload: dict[str, object]) -> tuple[int, dict[str, Any]]:
        result = await self.ws.request(payload)
        assert isinstance(result, dict), result
        return 200, result

    async def raw(self, _body: bytes, *, token: str | None = None) -> Any:
        raise NotImplementedError

    async def frame(self, text: str) -> Any:
        return await self.ws.send_raw(text)


def _hello_payload(example: str, step_id: str, *, session_id: str | None = None) -> dict[str, Any]:
    step = next(step for step in _fixture(example)['steps'] if step['id'] == step_id)
    payload = dict(step['request'])
    if session_id is not None:
        payload['session_id'] = session_id
    return payload


@pytest.mark.parametrize('transport', ['wss', 'https'])
async def test_browser_registration_example_reaches_first_hello_on_both_transports(
    transport: Literal['https', 'wss'],
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Complete registration-browser control steps over WSS and HTTPS."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    async with _control(worker_console_app, transport, _TOKEN) as control:
        status, hello = await control.send(_hello_payload('registration-browser.json', 'hello'))
        assert status == 200
        assert hello['protocol_version'] == 1
        assert hello['op'] == 'session.hello'
        assert hello['request_id'] == 'hello'
        assert hello['device_id'] == 'D2'
        assert hello['device_epoch'] == 8
        assert hello['ok'] is True
        assert 'session_id' not in hello
        body = hello['body']
        assert body['protocol_version'] == 1
        assert body['compatible'] is True
        assert body['reason'] is None
        assert body['capabilities'] == ['exec']
        assert body['server_time'] == '2026-12-23T01:00:22.000Z'
        session_id = body['session_id']
        assert isinstance(session_id, str) and session_id

        reconcile_payload = _hello_payload('registration-browser.json', 'reconcile', session_id=session_id)
        status, reconcile = await control.send(reconcile_payload)
        assert status == 200
        assert reconcile['ok'] is True
        assert reconcile['body'] == {'decisions': [], 'missing': []}
        assert reconcile['session_id'] == session_id

        claim_payload = _hello_payload('registration-browser.json', 'claim', session_id=session_id)
        status, claim = await control.send(claim_payload)
        assert status == 200
        assert claim['ok'] is True
        assert claim['body'] == {'assignments': [], 'missing': []}

    async with isolated_db() as db:
        owner = await db.get_one(DaemonOwner, administrator)
        assert owner.last_epoch == 8
        registration = await db.get_one(DaemonRegistration, (administrator, 8))
        assert registration.first_hello_at == datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
        assert registration.update_reason is None
        session = await db.get_one(DaemonSession, (administrator, 8))
        assert session.session_id == session_id
        assert session.daemon_version == '0.1.0+mock'
        assert session.capabilities == ['exec']
        assert session.compatible is True
        assert session.started_at == datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
        # Leaving the WebSocket block closes it normally; HTTPS has nothing to close.
        assert session.closed_at == (datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC) if transport == 'wss' else None)
        assert list(await db.scalars(select(Audit))) == []


@pytest.mark.parametrize('transport', ['wss', 'https'])
async def test_session_refused_example_rejects_old_session_and_expired_credential(
    transport: Literal['https', 'wss'],
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Refuse a replaced session and an expired credential over WSS and HTTPS."""
    await _seed_registration(isolated_db, administrator)
    async with _control(worker_console_app, transport, _TOKEN) as control:
        _, first = await control.send(_hello_payload('session-refused.json', 'hello'))
        session_id = first['body']['session_id']
        assert isinstance(session_id, str)

        clock[0] = datetime(2026, 12, 23, 1, 0, 30, tzinfo=UTC)
        _, again = await control.send(_hello_payload('session-refused.json', 'hello-again'))
        next_session_id = again['body']['session_id']
        assert isinstance(next_session_id, str) and next_session_id != session_id

        clock[0] = datetime(2026, 12, 23, 1, 0, 31, tzinfo=UTC)
        old = _hello_payload('session-refused.json', 'old-session', session_id=session_id)
        _, refused = await control.send(old)
        assert refused['ok'] is False
        assert refused['error'] == {'code': 'stale_session', 'retryable': False}
        assert refused['session_id'] == session_id

        async with isolated_db.begin() as db:
            registration = await db.get_one(DaemonRegistration, (administrator, 8))
            registration.credential_expires_at = datetime(2026, 12, 23, 1, 4, 0, tzinfo=UTC)
        clock[0] = datetime(2026, 12, 23, 1, 4, 0, tzinfo=UTC)
        _, expired = await control.send(_hello_payload('session-refused.json', 'expired', session_id=next_session_id))
        assert expired['ok'] is False
        assert expired['error'] == {'code': 'auth_expired', 'retryable': False}
        assert expired['session_id'] == next_session_id
    async with isolated_db() as db:
        assert list(await db.scalars(select(DaemonObservation))) == []


async def test_hello_protocol_mismatch_and_unimplemented_operations(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Record incompatible hellos and reject omitted or malformed operations in order."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    async with _control(worker_console_app, 'https', _TOKEN) as control:
        hello = _hello_payload('registration-browser.json', 'hello')
        hello['protocol_version'] = 0
        status, incompatible = await control.send(hello)
        assert status == 200
        assert incompatible['ok'] is False
        assert incompatible['error'] == {'code': 'incompatible_version', 'retryable': False}
        assert incompatible['protocol_version'] == 1
        async with isolated_db() as db:
            registration = await db.get_one(DaemonRegistration, (administrator, 8))
            assert registration.update_reason == 'protocol'
            assert registration.first_hello_at is None

        _, success = await control.send(_hello_payload('registration-browser.json', 'hello', session_id=None))
        session_id = success['body']['session_id']
        async with isolated_db() as db:
            assert (await db.get_one(DaemonRegistration, (administrator, 8))).update_reason is None

        artifact_payload = request_payload(
            op='artifacts.status',
            request_id='artifact-status',
            session_id=session_id,
            body={'task_id': 'T1', 'attempt_id': 'A1', 'dispatch_gen': 1, 'artifact_id': 'F1'},
        )
        _, artifact = await control.send(artifact_payload)
        assert artifact['ok'] is False
        assert artifact['error'] == {'code': 'capability_missing', 'retryable': False}

        start_payload = request_payload(
            op='tasks.start',
            request_id='task-start',
            session_id=session_id,
            body={'task_id': 'T1', 'attempt_id': 'A1', 'dispatch_gen': 1, 'spec_fingerprint': '0' * 64},
        )
        _, start = await control.send(start_payload)
        assert start['ok'] is False
        assert start['error'] == {'code': 'stale_dispatch', 'retryable': False}

        duplicate = (
            b'{"protocol_version":1,"op":"session.heartbeat","request_id":"dup","device_id":"D2","device_epoch":8,"session_id":"'
            + session_id.encode()
            + b'","body":{"heartbeat_seq":1,"heartbeat_seq":2}}'
        )
        response = await control.raw(duplicate, token=_TOKEN)
        assert response.status_code == 200
        assert response.json()['ok'] is False
        assert response.json()['error'] == {'code': 'invalid_request', 'retryable': False}

        response = await control.raw(duplicate, token=None)
        assert response.status_code == 401
        assert response.json() == {'error': {'code': 'auth_expired', 'retryable': False}}
        assert response.headers['cache-control'] == 'no-store'


async def _seed_completed_pairing(
    sessions: async_sessionmaker[AsyncSession], owner_id: UUID, *, exchanged_at: datetime
) -> UUID:
    pairing_id = uuid4()
    async with sessions.begin() as db:
        db.add(
            DaemonPairing(
                id=pairing_id,
                intent='register',
                login_method='browser',
                device_id='D2',
                device_name='모의 · Desk 2',
                os='macos',
                arch='arm64',
                checked_at=exchanged_at,
                expires_at=exchanged_at,
                owner_id=owner_id,
                state='completed',
                approved_epoch=0,
                approved_at=exchanged_at,
                exchanged_at=exchanged_at,
                epoch=8,
                redirect_uri='http://127.0.0.1:49152/callback',
                state_value='example-state',
                code_challenge='E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
            )
        )
    return pairing_id


async def test_pairing_progress_reports_connecting_update_required_and_activated(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Compute S12 phases from the accepted session and protocol update reason."""
    await _seed_registration(isolated_db, administrator)
    pairing_id = await _seed_completed_pairing(isolated_db, administrator, exchanged_at=_START)
    clock[0] = datetime(2026, 12, 23, 1, 0, 10, tzinfo=UTC)
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        cookie = {'Cookie': headers['Cookie']}

        async def phase() -> str:
            response = await client.get(f'{API}/daemon/pairings/{pairing_id}', headers=cookie)
            assert response.status_code == 200, response.text
            body = response.json()
            assert body['phase'] != 'awaiting_approval'
            return body['phase']

        assert await phase() == 'connecting'

    async with _control(worker_console_app, 'https', _TOKEN) as control:
        hello = _hello_payload('registration-browser.json', 'hello')
        hello['protocol_version'] = 0
        _, incompatible = await control.send(hello)
        assert incompatible['error']['code'] == 'incompatible_version'
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        cookie = {'Cookie': headers['Cookie']}
        response = await client.get(f'{API}/daemon/pairings/{pairing_id}', headers=cookie)
        assert response.json()['phase'] == 'update_required'

    clock[0] = datetime(2026, 12, 23, 1, 0, 30, tzinfo=UTC)
    async with _control(worker_console_app, 'https', _TOKEN) as control:
        _, success = await control.send(_hello_payload('registration-browser.json', 'hello'))
        assert success['ok'] is True
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        response = await client.get(f'{API}/daemon/pairings/{pairing_id}', headers={'Cookie': headers['Cookie']})
        assert response.json()['phase'] == 'activated'


async def test_pairing_progress_reconnect_required_then_activated_after_late_hello(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Move a late completed pairing from reconnect_required to activated after hello."""
    await _seed_registration(isolated_db, administrator)
    pairing_id = await _seed_completed_pairing(isolated_db, administrator, exchanged_at=_START)
    clock[0] = datetime(2026, 12, 23, 1, 1, 0, tzinfo=UTC)
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        response = await client.get(f'{API}/daemon/pairings/{pairing_id}', headers={'Cookie': headers['Cookie']})
        assert response.json()['phase'] == 'reconnect_required'

    async with _control(worker_console_app, 'https', _TOKEN) as control:
        _, success = await control.send(_hello_payload('registration-browser.json', 'hello'))
        assert success['ok'] is True
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        response = await client.get(f'{API}/daemon/pairings/{pairing_id}', headers={'Cookie': headers['Cookie']})
        assert response.json()['phase'] == 'activated'


async def test_control_limits_and_websocket_upgrade_rejections(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Check upgrade rejection, body and frame limits, and released database connections."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    with worker_console_app.borrow() as app:
        rejected = await WebSocketClient.connect(app)
        assert isinstance(rejected, WebSocketRejected)
        assert rejected.status == 401
        assert rejected.json() == {'error': {'code': 'auth_expired', 'retryable': False}}
        assert rejected.headers[b'cache-control'] == b'no-store'

        expired = await WebSocketClient.connect(app, headers={'Authorization': 'Bearer unknown-token'})
        assert isinstance(expired, WebSocketRejected)
        assert expired.status == 401
        assert expired.json() == {'error': {'code': 'auth_expired', 'retryable': False}}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            oversized = b'x' * 262_145
            response = await client.post(
                '/v1/control',
                content=oversized,
                headers={'Authorization': f'Bearer {_TOKEN}', 'Content-Type': 'application/json'},
            )
            assert response.status_code == 413
            assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
            assert response.headers['cache-control'] == 'no-store'

            wrong_method = await client.get('/v1/control')
            assert wrong_method.status_code in (404, 405)
            assert wrong_method.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
            assert wrong_method.headers['cache-control'] == 'no-store'

        ws = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {_TOKEN}'})
        assert isinstance(ws, WebSocketClient)
        async with ws:
            hello = await ws.request(_hello_payload('registration-browser.json', 'hello'))
            assert isinstance(hello, dict)
            assert hello['ok'] is True
            from typing import cast

            from backend.database.db import async_engine

            pool = cast('Any', async_engine.sync_engine.pool)
            assert pool.checkedout() == 0
            closed = await ws.send_raw('x' * 262_145)
            assert closed['type'] == 'websocket.close'
            assert closed['code'] == 1009


async def test_http_credential_precedes_envelope_and_ws_closes_unreadable_after_expiry(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Check the credential before an unreadable HTTPS envelope, and keep WSS unreadable frames at 1008."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    with worker_console_app.borrow() as app:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            active_headers = {'Authorization': f'Bearer {_TOKEN}', 'Content-Type': 'application/json'}
            active = await client.post('/v1/control', content=b'{', headers=active_headers)
            assert active.status_code == 400
            assert active.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
            assert active.headers['cache-control'] == 'no-store'

            missing = await client.post('/v1/control', content=b'{', headers={'Content-Type': 'application/json'})
            assert missing.status_code == 401
            assert missing.json() == {'error': {'code': 'auth_expired', 'retryable': False}}
            assert missing.headers['cache-control'] == 'no-store'

            unknown = await client.post(
                '/v1/control',
                content=b'{',
                headers={'Authorization': 'Bearer unknown-token', 'Content-Type': 'application/json'},
            )
            assert unknown.status_code == 401
            assert unknown.json() == {'error': {'code': 'auth_expired', 'retryable': False}}

        ws = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {_TOKEN}'})
        assert isinstance(ws, WebSocketClient)
        async with ws:
            async with isolated_db.begin() as db:
                registration = await db.get_one(DaemonRegistration, (administrator, 8))
                registration.credential_expires_at = datetime(2026, 12, 23, 0, 0, 0, tzinfo=UTC)
            closed = await ws.send_raw('{')
            assert closed['type'] == 'websocket.close'
            assert closed['code'] == 1008

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            expired = await client.post(
                '/v1/control',
                content=b'{',
                headers={'Authorization': f'Bearer {_TOKEN}', 'Content-Type': 'application/json'},
            )
            assert expired.status_code == 401
            assert expired.json() == {'error': {'code': 'auth_expired', 'retryable': False}}


async def test_hello_protocol_version_values_and_non_hello_rejection(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Treat any non-1 protocol version on hello as incompatible, with 1.0 equal to 1."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    async with _control(worker_console_app, 'https', _TOKEN) as control:
        for index, value in enumerate(['missing', '2', None, True, 0]):
            payload = _hello_payload('registration-browser.json', 'hello')
            payload['request_id'] = f'hello-incompatible-{index}'
            if value == 'missing':
                payload.pop('protocol_version')
            else:
                payload['protocol_version'] = value
            status, response = await control.send(payload)
            assert status == 200
            assert response['ok'] is False
            assert response['error'] == {'code': 'incompatible_version', 'retryable': False}
            assert response['protocol_version'] == 1
            assert 'session_id' not in response
        async with isolated_db() as db:
            registration = await db.get_one(DaemonRegistration, (administrator, 8))
            assert registration.update_reason == 'protocol'
            assert list(await db.scalars(select(DaemonSession))) == []

        accepted = _hello_payload('registration-browser.json', 'hello')
        accepted['request_id'] = 'hello-float'
        accepted['protocol_version'] = 1.0
        _, response = await control.send(accepted)
        assert response['ok'] is True
        session_id = response['body']['session_id']
        async with isolated_db() as db:
            registration = await db.get_one(DaemonRegistration, (administrator, 8))
            assert registration.update_reason is None

        beat = next(step for step in _fixture('session-heartbeat.json')['steps'] if step['id'] == 'beat-1')['request']
        for index, value in enumerate(['missing', '2', None, True, 0]):
            payload = dict(beat)
            payload['request_id'] = f'beat-invalid-{index}'
            payload['session_id'] = session_id
            if value == 'missing':
                payload.pop('protocol_version')
            else:
                payload['protocol_version'] = value
            status, response = await control.send(payload)
            assert status == 200
            assert response['ok'] is False
            assert response['error'] == {'code': 'invalid_request', 'retryable': False}
            assert response['session_id'] == session_id

        float_beat = dict(beat)
        float_beat['request_id'] = 'beat-float'
        float_beat['session_id'] = session_id
        float_beat['protocol_version'] = 1.0
        _, float_response = await control.send(float_beat)
        assert float_response['ok'] is True
        assert float_response['body']['accepted'] is True

        long_effort = _hello_payload('registration-browser.json', 'hello')
        long_effort['request_id'] = 'hello-long-effort'
        long_effort['body']['providers'][0]['models'][0]['efforts'][0] = 'x' * 129
        _, long_response = await control.send(long_effort)
        assert long_response['ok'] is True


async def test_control_rejects_invalid_strings_and_deep_json(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Reject lone surrogates, deep JSON, and NUL or surrogate strings in stored fields."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    surrogate_envelope = (
        b'{"protocol_version":1,"op":"session.hello","request_id":"\\ud800",'
        b'"device_id":"D2","device_epoch":8,"body":{}}'
    )
    deep_json = b'[' * 1500 + b']' * 1500
    with worker_console_app.borrow() as app:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            headers = {'Authorization': f'Bearer {_TOKEN}', 'Content-Type': 'application/json'}
            for body in (surrogate_envelope, deep_json):
                response = await client.post('/v1/control', content=body, headers=headers)
                assert response.status_code == 400
                assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
                assert response.headers['cache-control'] == 'no-store'
                missing = await client.post('/v1/control', content=body, headers={'Content-Type': 'application/json'})
                assert missing.status_code == 401
                assert missing.json() == {'error': {'code': 'auth_expired', 'retryable': False}}

        for raw in (surrogate_envelope.decode(), deep_json.decode()):
            ws = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {_TOKEN}'})
            assert isinstance(ws, WebSocketClient)
            async with ws:
                closed = await ws.send_raw(raw)
                assert closed['type'] == 'websocket.close'
                assert closed['code'] == 1008

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            headers = {'Authorization': f'Bearer {_TOKEN}', 'Content-Type': 'application/json'}
            mutators = {
                'daemon-version-nul': lambda body: body.__setitem__('daemon_version', 'bad\x00v'),
                'daemon-version-surrogate': lambda body: body.__setitem__('daemon_version', 'bad\ud800v'),
                'provider-version-nul': lambda body: body['providers'][0].__setitem__('version', 'bad\x00v'),
                'provider-version-surrogate': lambda body: body['providers'][0].__setitem__('version', 'bad\ud800v'),
                'isolation-reason-surrogate': lambda body: body.__setitem__(
                    'isolation', {'mode': 'process', 'ready': False, 'reason': 'bad\ud800v'}
                ),
            }
            for index, (name, mutate) in enumerate(mutators.items()):
                payload = _hello_payload('registration-browser.json', 'hello')
                payload['request_id'] = f'bad-string-{index}'
                mutate(payload['body'])
                response = await client.post(
                    '/v1/control',
                    content=json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode('utf-8'),
                    headers=headers,
                )
                assert response.status_code == 200, name
                data = response.json()
                assert data['ok'] is False, name
                assert data['error'] == {'code': 'invalid_request', 'retryable': False}, name

    async with isolated_db() as db:
        registration = await db.get_one(DaemonRegistration, (administrator, 8))
        assert registration.update_reason is None
        assert list(await db.scalars(select(DaemonSession))) == []


async def test_concurrent_hellos_leave_one_valid_session(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Serialize concurrent hellos so the database and heartbeat accept only one session."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    with worker_console_app.borrow() as app:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
            payloads = []
            for index in range(2):
                payload = _hello_payload('registration-browser.json', 'hello')
                payload['request_id'] = f'hello-concurrent-{index}'
                payloads.append(payload)
            responses = await asyncio.gather(
                *(
                    client.post(
                        '/v1/control',
                        json=payload,
                        headers={'Authorization': f'Bearer {_TOKEN}'},
                    )
                    for payload in payloads
                )
            )
            assert [response.status_code for response in responses] == [200, 200]
            bodies = [response.json() for response in responses]
            assert all(body['ok'] is True for body in bodies)
            session_ids = [body['body']['session_id'] for body in bodies]
            assert len(set(session_ids)) == 2

            async with isolated_db() as db:
                rows = list(await db.scalars(select(DaemonSession)))
                assert len(rows) == 1
                assert rows[0].session_id in session_ids

            beat = next(step for step in _fixture('session-heartbeat.json')['steps'] if step['id'] == 'beat-1')[
                'request'
            ]['body']
            results = []
            for index, session_id in enumerate(session_ids):
                payload = request_payload(
                    op='session.heartbeat',
                    request_id=f'beat-concurrent-{index}',
                    session_id=session_id,
                    body=beat,
                )
                response = await client.post(
                    '/v1/control',
                    json=payload,
                    headers={'Authorization': f'Bearer {_TOKEN}'},
                )
                results.append(response.json())
            assert [result['ok'] for result in results].count(True) == 1
            assert [result['error']['code'] for result in results if not result['ok']] == ['stale_session']


async def test_pairing_progress_requires_update_without_exec_capability(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Report update_required on S12 when a hello does not negotiate exec."""
    await _seed_registration(isolated_db, administrator)
    pairing_id = await _seed_completed_pairing(isolated_db, administrator, exchanged_at=_START)
    clock[0] = datetime(2026, 12, 23, 1, 0, 10, tzinfo=UTC)
    async with _control(worker_console_app, 'https', _TOKEN) as control:
        payload = _hello_payload('registration-browser.json', 'hello')
        payload['request_id'] = 'hello-no-exec'
        payload['body']['capabilities'] = ['review']
        _, response = await control.send(payload)
        assert response['ok'] is True
        assert response['body']['compatible'] is False
        assert response['body']['reason'] == 'capability_missing'
        assert response['body']['capabilities'] == ['exec']

    async with isolated_db() as db:
        registration = await db.get_one(DaemonRegistration, (administrator, 8))
        assert registration.update_reason == 'capability'
        assert registration.first_hello_at is None
        session = await db.get_one(DaemonSession, (administrator, 8))
        assert session.compatible is False
        assert session.capabilities == []
    async with client_for_console() as client:
        headers = await issue_session_headers(isolated_db, administrator)
        response = await client.get(f'{API}/daemon/pairings/{pairing_id}', headers={'Cookie': headers['Cookie']})
        assert response.json()['phase'] == 'update_required'


@pytest.mark.parametrize('transport', ['https', 'wss'])
async def test_invalid_session_id_surrogate_returns_invalid_request_without_echo(
    transport: Literal['https', 'wss'],
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Reject a surrogate session_id with invalid_request and omit it from the response."""
    await _seed_registration(isolated_db, administrator)
    clock[0] = datetime(2026, 12, 23, 1, 0, 22, tzinfo=UTC)
    beat = next(step for step in _fixture('session-heartbeat.json')['steps'] if step['id'] == 'beat-1')['request']
    payload = dict(beat)
    payload['request_id'] = 'surrogate-session'
    payload['session_id'] = '\ud800'
    payload['device_id'] = 'D2'
    payload['device_epoch'] = 8
    text = json.dumps(payload, ensure_ascii=True, separators=(',', ':'))
    with worker_console_app.borrow() as app:
        if transport == 'https':
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
                response = await client.post(
                    '/v1/control',
                    content=text.encode('utf-8'),
                    headers={'Authorization': f'Bearer {_TOKEN}', 'Content-Type': 'application/json'},
                )
                assert response.status_code == 200
                data = response.json()
        else:
            ws = await WebSocketClient.connect(app, headers={'Authorization': f'Bearer {_TOKEN}'})
            assert isinstance(ws, WebSocketClient)
            async with ws:
                message = await ws.send_raw(text)
                assert message['type'] == 'websocket.send'
                message['text'].encode('utf-8')
                data = json.loads(message['text'])
    assert data['protocol_version'] == 1
    assert data['op'] == 'session.heartbeat'
    assert data['request_id'] == 'surrogate-session'
    assert data['ok'] is False
    assert data['error'] == {'code': 'invalid_request', 'retryable': False}
    assert 'session_id' not in data


async def _retire_elsewhere(sessions: async_sessionmaker[AsyncSession], owner_id: UUID, reason: str) -> None:
    """End the registration as another server process would, without telling this one."""
    async with sessions.begin() as db:
        registration = await db.get_one(DaemonRegistration, (owner_id, 8))
        registration.retired_at = _START
        registration.retire_reason = reason


@pytest.mark.parametrize('reason', ['replaced', 'revoked'])
async def test_open_websocket_of_an_ended_registration_is_closed(
    reason: str,
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close an idle connection, and refuse the reconnection with the reason the PC acts on."""
    monkeypatch.setattr('backend.app.daemon.api.v1.control.CONTROL_RETIREMENT_CHECK_SECONDS', 0.05)
    await _seed_registration(isolated_db, administrator)
    headers = {'Authorization': f'Bearer {_TOKEN}'}
    with worker_console_app.borrow() as app:
        ws = await WebSocketClient.connect(app, headers=headers)
        assert isinstance(ws, WebSocketClient)
        async with ws:
            hello = await ws.request(_hello_payload('registration-browser.json', 'hello'))
            assert isinstance(hello, dict)
            assert hello['ok'] is True

            await _retire_elsewhere(isolated_db, administrator, reason)

            assert (await ws.closed_by_server()).code == 1000
        rejected = await WebSocketClient.connect(app, headers=headers)
    assert isinstance(rejected, WebSocketRejected)
    assert rejected.status == 401
    assert rejected.json() == {'error': {'code': 'stale_epoch', 'retryable': False}}


@pytest.mark.parametrize('transport', ['wss', 'https'])
async def test_replaced_example_refuses_the_old_generations_heartbeat(
    transport: Literal['https', 'wss'],
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    worker_console_app: WorkerConsoleApp,
    clock: list[datetime],
) -> None:
    """Answer the registration-replaced example's old heartbeat without recording that the PC is alive."""
    await _seed_registration(isolated_db, administrator)
    steps = {step['id']: step for step in _fixture('registration-replaced.json')['steps']}
    async with _control(worker_console_app, transport, _TOKEN) as control:
        _, hello = await control.send(steps['hello']['request'])
        session_id = hello['body']['session_id']
        await _retire_elsewhere(isolated_db, administrator, 'replaced')

        status, answer = await control.send(steps['old-beat']['request'] | {'session_id': session_id})

    assert status == 200
    assert answer == steps['old-beat']['response'] | {'session_id': session_id}
    async with isolated_db() as db:
        assert await db.get(DaemonObservation, (administrator, 8)) is None
        assert (await db.get_one(DaemonSession, (administrator, 8))).closed_at is None
