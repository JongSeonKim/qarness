"""Control run loop for the mock daemon over WSS or HTTPS."""

import json
import random
import threading
import time

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx

from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.sync.client import ClientConnection
from websockets.sync.client import connect as ws_connect

from qarness_mock_daemon import constants
from qarness_mock_daemon.connect import format_contract_time
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.origin import normalize_origin
from qarness_mock_daemon.state import ProfileLock, ProfilePaths, load_state, profile_paths, read_scene, write_state

Transport = Literal['wss', 'https']


@dataclass(frozen=True, slots=True)
class _Registration:
    origin: str
    access_token: str
    device_id: str
    device_epoch: int


class _TransientError(Exception):
    """A temporary transport or server condition that the run loop retries."""


class _SessionStaleError(Exception):
    """The controller no longer accepts the session and needs a new hello."""


class _PermanentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _load_registration(paths: ProfilePaths, state: dict[str, Any]) -> _Registration:
    origin_value = state.get('server_origin')
    registration = state.get('registration')
    if not isinstance(origin_value, str) or not isinstance(registration, dict):
        raise MockDaemonError('the profile has no registration; run connect first')
    origin = normalize_origin(origin_value)
    access_token = registration.get('access_token')
    device_id = registration.get('device_id')
    device_epoch = registration.get('device_epoch')
    token_type = registration.get('token_type')
    if (
        not isinstance(access_token, str)
        or not access_token
        or not isinstance(device_id, str)
        or not device_id
        or not isinstance(device_epoch, int)
        or isinstance(device_epoch, bool)
        or device_epoch < 1
        or token_type != 'Bearer'
    ):
        raise MockDaemonError('the stored registration is not valid; run connect again')
    return _Registration(origin=origin, access_token=access_token, device_id=device_id, device_epoch=device_epoch)


def _isolation(scene: str) -> dict[str, object]:
    ready = scene != 'not-ready'
    return {
        'mode': 'process',
        'ready': ready,
        'reason': None if ready else constants.NOT_READY_REASON,
    }


def _provider_report(provider: str, observed_at: str) -> dict[str, object]:
    models = [
        {
            'id': 'mock-exec',
            'roles': ['exec'],
            'efforts': ['low', 'medium', 'high'],
            'default_effort': 'medium',
        },
        {
            'id': 'mock-review',
            'roles': ['review'],
            'efforts': ['low', 'medium', 'high'],
            'default_effort': 'medium',
        },
    ]
    return {
        'provider': provider,
        'installed': True,
        'version': 'mock',
        'login': 'authenticated',
        'observed_at': observed_at,
        'reason': None,
        'models': models,
        'roles': [
            {'role': 'exec', 'ready': True, 'reason': None},
            {'role': 'review', 'ready': True, 'reason': None},
        ],
    }


def _providers(observed_at: str) -> list[dict[str, object]]:
    return [_provider_report('claude_code', observed_at), _provider_report('codex', observed_at)]


def _hello_body(scene: str, observed_at: str) -> dict[str, object]:
    return {
        'daemon_version': constants.DAEMON_VERSION,
        'capabilities': list(constants.CLIENT_CAPABILITIES),
        'isolation': _isolation(scene),
        'providers': _providers(observed_at),
        'observed_at': observed_at,
    }


def _heartbeat_body(seq: int, scene: str, observed_at: str) -> dict[str, object]:
    return {
        'heartbeat_seq': seq,
        'observed_at': observed_at,
        'isolation': _isolation(scene),
        'isolation_observed_at': observed_at,
        'providers': _providers(observed_at),
        'capacity': {
            'pc': {'used': 0, 'limit': constants.SLOTS_PER_OS_USER},
            'providers': [
                {'provider': 'claude_code', 'used': 0, 'limit': constants.SLOTS_PER_PROVIDER},
                {'provider': 'codex', 'used': 0, 'limit': constants.SLOTS_PER_PROVIDER},
            ],
        },
    }


def _now_text() -> str:
    return format_contract_time(datetime.now(UTC))


def _request_payload(
    *,
    op: str,
    body: dict[str, object],
    registration: _Registration,
    session_id: str | None,
    protocol_version: int,
) -> dict[str, object]:
    payload: dict[str, object] = {
        'protocol_version': protocol_version,
        'op': op,
        'request_id': f'{op}:{uuid4().hex}',
        'device_id': registration.device_id,
        'device_epoch': registration.device_epoch,
        'body': body,
    }
    if session_id is not None:
        payload['session_id'] = session_id
    return payload


def _validate_response(data: object, payload: dict[str, object]) -> dict[str, object]:
    if not isinstance(data, dict):
        raise _PermanentError('invalid_response', 'the controller response is not a JSON object')
    if data.get('protocol_version') != constants.SUPPORTED_PROTOCOL_VERSION:
        raise _PermanentError('invalid_response', 'the controller response has an unsupported protocol version')
    for key in ('op', 'request_id', 'device_id', 'device_epoch'):
        if data.get(key) != payload.get(key):
            raise _PermanentError('invalid_response', f'the controller response does not match the request {key}')
    ok = data.get('ok')
    if not isinstance(ok, bool):
        raise _PermanentError('invalid_response', 'the controller response does not carry an ok flag')
    if ok:
        if not isinstance(data.get('body'), dict) or 'error' in data:
            raise _PermanentError('invalid_response', 'the controller response has an invalid body')
    elif not isinstance(data.get('error'), dict) or 'body' in data:
        raise _PermanentError('invalid_response', 'the controller response has an invalid error')
    return data


def _interpret(response: dict[str, object]) -> dict[str, object]:
    if response['ok']:
        body = response['body']
        assert isinstance(body, dict)
        return body
    error = response['error']
    assert isinstance(error, dict)
    code = error.get('code')
    retryable = error.get('retryable')
    if not isinstance(code, str) or not code or not isinstance(retryable, bool):
        raise _PermanentError('invalid_response', 'the controller error does not match the contract')
    if code == 'stale_session':
        raise _SessionStaleError
    if code == 'stale_epoch':
        raise _PermanentError('stale_epoch', 'stale_epoch: the controller no longer accepts this registration')
    if code == 'auth_expired':
        raise _PermanentError('auth_expired', 'auth_expired: sign in again to reconnect')
    if code == 'incompatible_version':
        raise _PermanentError('incompatible_version', 'incompatible_version: update the daemon to continue')
    if retryable:
        raise _TransientError(code)
    raise _PermanentError(code, f'{code}: the controller refused the request')


def _perform(
    request: Callable[[dict[str, object]], dict[str, object]], payload: dict[str, object]
) -> dict[str, object]:
    response = _validate_response(request(payload), payload)
    return _interpret(response)


def _negotiate(
    request: Callable[[dict[str, object]], dict[str, object]],
    registration: _Registration,
    paths: ProfilePaths,
    stop_event: threading.Event | None = None,
) -> str:
    while True:
        if _stopping(stop_event):
            raise _TransientError('stopped')
        scene = read_scene(paths)
        protocol_version = (
            constants.OLD_PROTOCOL_VERSION if scene == 'old-protocol' else constants.SUPPORTED_PROTOCOL_VERSION
        )
        observed_at = _now_text()
        hello_payload = _request_payload(
            op='session.hello',
            body=_hello_body(scene, observed_at),
            registration=registration,
            session_id=None,
            protocol_version=protocol_version,
        )
        hello_body = _perform(request, hello_payload)
        compatible = hello_body.get('compatible')
        if not isinstance(compatible, bool):
            raise _PermanentError('invalid_response', 'the controller hello response has no compatible flag')
        if not compatible:
            reason = hello_body.get('reason')
            if not isinstance(reason, str) or not reason:
                reason = 'capability_missing'
            raise _PermanentError(reason, f'update_required: {reason}')
        session_id = hello_body.get('session_id')
        if not isinstance(session_id, str) or not session_id:
            raise _PermanentError('invalid_response', 'the controller hello response has no session_id')
        try:
            _perform(
                request,
                _request_payload(
                    op='tasks.reconcile',
                    body={'held_task_ids': [], 'held': []},
                    registration=registration,
                    session_id=session_id,
                    protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
                ),
            )
            _perform(
                request,
                _request_payload(
                    op='tasks.claim',
                    body={'limit': 1, 'held_task_ids': [], 'held': []},
                    registration=registration,
                    session_id=session_id,
                    protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
                ),
            )
        except _SessionStaleError:
            continue
        return session_id


def _backoff_delay(attempt: int) -> float:
    delays = constants.WS_RECONNECT_SECONDS
    delay = delays[min(attempt, len(delays) - 1)]
    return float(delay) * random.uniform(0.8, 1.0)


def _wait(seconds: float, stop_event: threading.Event | None) -> None:
    if seconds <= 0:
        return
    if stop_event is not None:
        stop_event.wait(seconds)
    else:
        time.sleep(seconds)


def _stopping(stop_event: threading.Event | None) -> bool:
    return stop_event is not None and stop_event.is_set()


def _plain_error_from_http(response: httpx.Response) -> tuple[str, bool] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get('error')
    if isinstance(error, dict):
        code = error.get('code')
        retryable = error.get('retryable')
        if isinstance(code, str) and isinstance(retryable, bool):
            return code, retryable
        if isinstance(code, str):
            return code, False
    if isinstance(error, str) and error:
        return error, False
    return None


def _handle_http_error(status: int, code: str | None, *, retryable: bool | None) -> None:
    if status >= 500:
        raise _TransientError(code or 'unavailable')
    if code == 'stale_epoch':
        raise _PermanentError('stale_epoch', 'stale_epoch: the controller no longer accepts this registration')
    if code == 'auth_expired':
        raise _PermanentError('auth_expired', 'auth_expired: sign in again to reconnect')
    if code == 'incompatible_version':
        raise _PermanentError('incompatible_version', 'incompatible_version: update the daemon to continue')
    if status == 401:
        raise _PermanentError('auth_expired', 'auth_expired: sign in again to reconnect')
    if retryable:
        raise _TransientError(code or 'unavailable')
    raise _PermanentError(code or 'invalid_request', f'{code or "invalid_request"}: the controller refused the request')


def _http_request(
    client: httpx.Client,
    registration: _Registration,
    payload: dict[str, object],
) -> dict[str, object]:
    try:
        response = client.post(
            f'{registration.origin}/v1/control',
            headers={'Authorization': f'Bearer {registration.access_token}'},
            json=payload,
        )
    except httpx.HTTPError as exc:
        raise _TransientError('transport failed') from exc
    if response.status_code != 200:
        parsed = _plain_error_from_http(response)
        code, retryable = parsed if parsed is not None else (None, False)
        _handle_http_error(response.status_code, code, retryable=retryable)
        raise _PermanentError('invalid_response', 'the controller returned an unexpected status')
    try:
        data = response.json()
    except ValueError as exc:
        raise _PermanentError('invalid_response', 'the controller response is not valid JSON') from exc
    return _validate_response(data, payload)


def _run_https_session(
    client: httpx.Client,
    registration: _Registration,
    paths: ProfilePaths,
    stop_event: threading.Event | None,
    on_ready: Callable[[], None],
) -> None:
    def request(payload: dict[str, object]) -> dict[str, object]:
        return _http_request(client, registration, payload)

    session_id = _negotiate(request, registration, paths, stop_event)
    on_ready()
    heartbeat_seq = 0
    next_heartbeat = time.monotonic()
    next_reconcile = next_heartbeat + constants.RECONCILE_INTERVAL_SECONDS
    while not _stopping(stop_event):
        if time.monotonic() >= next_heartbeat:
            heartbeat_seq += 1
            scene = read_scene(paths)
            payload = _request_payload(
                op='session.heartbeat',
                body=_heartbeat_body(heartbeat_seq, scene, _now_text()),
                registration=registration,
                session_id=session_id,
                protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
            )
            try:
                _perform(request, payload)
            except _SessionStaleError:
                session_id = _negotiate(request, registration, paths, stop_event)
                next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
                next_heartbeat = time.monotonic()
                continue
            next_heartbeat = time.monotonic() + constants.HEARTBEAT_INTERVAL_SECONDS
        if time.monotonic() >= next_reconcile:
            try:
                _perform(
                    request,
                    _request_payload(
                        op='tasks.reconcile',
                        body={'held_task_ids': [], 'held': []},
                        registration=registration,
                        session_id=session_id,
                        protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
                    ),
                )
                _perform(
                    request,
                    _request_payload(
                        op='tasks.claim',
                        body={'limit': 1, 'held_task_ids': [], 'held': []},
                        registration=registration,
                        session_id=session_id,
                        protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
                    ),
                )
            except _SessionStaleError:
                session_id = _negotiate(request, registration, paths, stop_event)
                next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
                next_heartbeat = time.monotonic()
                continue
            next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
        remaining = min(next_heartbeat, next_reconcile) - time.monotonic()
        if remaining > 0:
            slice_seconds = remaining if stop_event is not None else min(remaining, constants.HTTPS_POLL_SECONDS)
            _wait(slice_seconds if stop_event is None else min(slice_seconds, 0.2), stop_event)


def _connection_error(exc: ConnectionClosed | OSError) -> Exception:
    if isinstance(exc, ConnectionClosed) and exc.rcvd is not None and exc.rcvd.code in (1008, 1009):
        return _PermanentError('invalid_request', 'invalid_request: the controller closed the connection')
    return _TransientError('connection lost')


def _ws_url(origin: str) -> str:
    if origin.startswith('https://'):
        return 'wss://' + origin.removeprefix('https://')
    return 'ws://' + origin.removeprefix('http://')


def _ws_request(connection: ClientConnection, payload: dict[str, object]) -> dict[str, object]:
    try:
        connection.send(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
        deadline = time.monotonic() + constants.RESPONSE_TIMEOUT_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _TransientError('response timeout')
            raw = connection.recv(timeout=remaining)
            if isinstance(raw, bytes):
                continue
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise _PermanentError('invalid_response', 'the controller response is not valid JSON') from exc
            if not isinstance(data, dict) or data.get('request_id') != payload.get('request_id'):
                continue
            return _validate_response(data, payload)
    except TimeoutError as exc:
        raise _TransientError('response timeout') from exc
    except (ConnectionClosed, OSError) as exc:
        raise _connection_error(exc) from exc


def _ws_wait(connection: ClientConnection, timeout: float) -> None:
    try:
        connection.recv(timeout=timeout)
    except TimeoutError:
        return
    except (ConnectionClosed, OSError) as exc:
        raise _connection_error(exc) from exc


@contextmanager
def _open_websocket(registration: _Registration) -> Any:
    try:
        connection = ws_connect(
            f'{_ws_url(registration.origin)}/v1/control',
            additional_headers={'Authorization': f'Bearer {registration.access_token}'},
            open_timeout=constants.RESPONSE_TIMEOUT_SECONDS,
            close_timeout=constants.RESPONSE_TIMEOUT_SECONDS,
            proxy=None,
        )
    except InvalidStatus as exc:
        parsed = _plain_error_from_http_response_bytes(bytes(exc.response.body))
        code, retryable = parsed if parsed is not None else (None, False)
        _handle_http_error(exc.response.status_code, code, retryable=retryable)
        raise _PermanentError('invalid_response', 'the controller rejected the WebSocket upgrade') from exc
    except (OSError, TimeoutError, WebSocketException) as exc:
        raise _TransientError('connection failed') from exc
    with connection:
        yield connection


def _plain_error_from_http_response_bytes(body: bytes) -> tuple[str, bool] | None:
    try:
        payload = json.loads(body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get('error')
    if not isinstance(error, dict):
        return None
    code = error.get('code')
    retryable = error.get('retryable')
    if isinstance(code, str) and isinstance(retryable, bool):
        return code, retryable
    if isinstance(code, str):
        return code, False
    return None


def _run_wss_session(
    connection: ClientConnection,
    registration: _Registration,
    paths: ProfilePaths,
    stop_event: threading.Event | None,
    on_ready: Callable[[], None],
) -> None:
    def request(payload: dict[str, object]) -> dict[str, object]:
        return _ws_request(connection, payload)

    session_id = _negotiate(request, registration, paths, stop_event)
    on_ready()
    heartbeat_seq = 0
    next_heartbeat = time.monotonic()
    next_reconcile = next_heartbeat + constants.RECONCILE_INTERVAL_SECONDS
    while not _stopping(stop_event):
        if time.monotonic() >= next_heartbeat:
            heartbeat_seq += 1
            scene = read_scene(paths)
            payload = _request_payload(
                op='session.heartbeat',
                body=_heartbeat_body(heartbeat_seq, scene, _now_text()),
                registration=registration,
                session_id=session_id,
                protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
            )
            try:
                _perform(request, payload)
            except _SessionStaleError:
                session_id = _negotiate(request, registration, paths, stop_event)
                next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
                next_heartbeat = time.monotonic()
                continue
            next_heartbeat = time.monotonic() + constants.HEARTBEAT_INTERVAL_SECONDS
        if time.monotonic() >= next_reconcile:
            try:
                _perform(
                    request,
                    _request_payload(
                        op='tasks.reconcile',
                        body={'held_task_ids': [], 'held': []},
                        registration=registration,
                        session_id=session_id,
                        protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
                    ),
                )
                _perform(
                    request,
                    _request_payload(
                        op='tasks.claim',
                        body={'limit': 1, 'held_task_ids': [], 'held': []},
                        registration=registration,
                        session_id=session_id,
                        protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
                    ),
                )
            except _SessionStaleError:
                session_id = _negotiate(request, registration, paths, stop_event)
                next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
                next_heartbeat = time.monotonic()
                continue
            next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
        remaining = min(next_heartbeat, next_reconcile) - time.monotonic()
        if remaining > 0:
            timeout = min(remaining, 0.2) if stop_event is not None else remaining
            _ws_wait(connection, timeout)


def _run_transport(
    registration: _Registration,
    paths: ProfilePaths,
    transport: Transport,
    stop_event: threading.Event | None,
) -> None:
    attempt = 0

    def ready() -> None:
        nonlocal attempt
        attempt = 0

    client = httpx.Client(
        timeout=httpx.Timeout(constants.RESPONSE_TIMEOUT_SECONDS),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        while not _stopping(stop_event):
            try:
                if transport == 'wss':
                    with _open_websocket(registration) as connection:
                        _run_wss_session(connection, registration, paths, stop_event, ready)
                else:
                    _run_https_session(client, registration, paths, stop_event, ready)
            except _TransientError:
                _wait(_backoff_delay(attempt), stop_event)
                attempt += 1
            else:
                return
    finally:
        client.close()


def clear_registration(paths: ProfilePaths, state: dict[str, Any]) -> None:
    state.pop('registration', None)
    write_state(paths, state)


def run(
    *,
    profile: str = 'default',
    transport: Transport = 'wss',
    home: Path | None = None,
    stop_event: threading.Event | None = None,
) -> None:
    """Negotiate and keep sending control requests until stopped or refused."""
    paths = profile_paths(profile, home=home)
    with ProfileLock(paths):
        state = load_state(paths)
        registration = _load_registration(paths, state)
        try:
            _run_transport(registration, paths, transport, stop_event)
        except _PermanentError as exc:
            if exc.code == 'stale_epoch':
                clear_registration(paths, state)
            raise MockDaemonError(exc.message) from None
