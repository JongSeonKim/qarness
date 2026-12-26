"""Control messages and HTTPS and WebSocket transport for the mock daemon."""

import json
import time

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Never
from uuid import uuid4

import httpx

from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.sync.client import ClientConnection
from websockets.sync.client import connect as ws_connect

from qarness_mock_daemon import constants

# Codes that end the run because the registration or the daemon itself has to change.
_FINAL_REFUSALS = {
    'stale_epoch': 'stale_epoch: the controller no longer accepts this registration',
    'auth_expired': 'auth_expired: sign in again to reconnect',
    'incompatible_version': 'incompatible_version: update the daemon to continue',
}


@dataclass(frozen=True, slots=True)
class _Registration:
    origin: str
    access_token: str
    device_id: str
    device_epoch: int


class _TransientError(Exception):
    """A temporary transport or server condition that the run loop retries."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _RestartError(Exception):
    """The crash scene asks to open a new session before reporting the unknown outcome."""


class _PermanentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _new_request_id(op: str) -> str:
    return f'{op}:{uuid4().hex}'


def _request_payload(
    *,
    op: str,
    body: dict[str, object],
    registration: _Registration,
    session_id: str | None,
    protocol_version: int,
    request_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        'protocol_version': protocol_version,
        'op': op,
        'request_id': request_id or _new_request_id(op),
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
        raise _TransientError('stale_session')
    if code in _FINAL_REFUSALS:
        raise _PermanentError(code, _FINAL_REFUSALS[code])
    if retryable:
        raise _TransientError(code)
    raise _PermanentError(code, f'{code}: the controller refused the request')


def _perform(
    request: Callable[[dict[str, object]], dict[str, object]], payload: dict[str, object]
) -> dict[str, object]:
    response = _validate_response(request(payload), payload)
    return _interpret(response)


def _error_object(error: object) -> tuple[str, bool] | None:
    if not isinstance(error, dict):
        return None
    code = error.get('code')
    if not isinstance(code, str):
        return None
    retryable = error.get('retryable')
    return code, retryable if isinstance(retryable, bool) else False


def _plain_error_from_http(response: httpx.Response) -> tuple[str, bool] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get('error')
    if isinstance(error, str) and error:
        return error, False
    return _error_object(error)


def _handle_http_error(status: int, code: str | None, *, retryable: bool | None) -> Never:
    if status >= 500:
        raise _TransientError(code or 'unavailable')
    if code in _FINAL_REFUSALS:
        raise _PermanentError(code, _FINAL_REFUSALS[code])
    if status == 401:
        raise _PermanentError('auth_expired', _FINAL_REFUSALS['auth_expired'])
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
    try:
        data = response.json()
    except ValueError as exc:
        raise _PermanentError('invalid_response', 'the controller response is not valid JSON') from exc
    return _validate_response(data, payload)


def _connection_error(exc: ConnectionClosed | OSError) -> Exception:
    if isinstance(exc, ConnectionClosed) and exc.rcvd is not None and exc.rcvd.code in (1008, 1009):
        return _PermanentError('invalid_request', 'invalid_request: the controller closed the connection')
    return _TransientError('connection lost')


def _ws_url(origin: str) -> str:
    if origin.startswith('https://'):
        return 'wss://' + origin.removeprefix('https://')
    return 'ws://' + origin.removeprefix('http://')


def _is_server_request(data: dict[str, object]) -> bool:
    return (
        data.get('op') in ('tasks.cancel', 'tasks.wake')
        and 'ok' not in data
        and isinstance(data.get('request_id'), str)
    )


def _ws_request(
    connection: ClientConnection,
    payload: dict[str, object],
    on_frame: Callable[[dict[str, object]], None],
) -> dict[str, object]:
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
            if not isinstance(data, dict):
                continue
            if data.get('request_id') != payload.get('request_id'):
                if _is_server_request(data):
                    on_frame(data)
                continue
            return _validate_response(data, payload)
    except TimeoutError as exc:
        raise _TransientError('response timeout') from exc
    except (ConnectionClosed, OSError) as exc:
        raise _connection_error(exc) from exc


def _ws_wait(connection: ClientConnection, timeout: float, on_frame: Callable[[dict[str, object]], None]) -> None:
    try:
        raw = connection.recv(timeout=timeout)
    except TimeoutError:
        return
    except (ConnectionClosed, OSError) as exc:
        raise _connection_error(exc) from exc
    if isinstance(raw, bytes):
        return
    try:
        data = json.loads(raw)
    except ValueError:
        return
    if isinstance(data, dict) and _is_server_request(data):
        on_frame(data)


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
    except (OSError, TimeoutError, WebSocketException) as exc:
        raise _TransientError('connection failed') from exc
    with connection:
        yield connection


def _plain_error_from_http_response_bytes(body: bytes) -> tuple[str, bool] | None:
    try:
        payload = json.loads(body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None
    return _error_object(payload.get('error')) if isinstance(payload, dict) else None
