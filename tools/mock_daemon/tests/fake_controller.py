"""Fake controller replaying daemon example responses for mock daemon tests."""

import json
import threading
import time

from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, cast
from urllib.parse import parse_qsl, urlsplit

from qarness_mock_daemon.constants import (
    DEVICE_CODE_INTERVAL_SECONDS,
)

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / 'tests' / 'fixtures' / 'daemon'


def load_fixture(name: str) -> dict[str, Any]:
    return cast('dict[str, Any]', json.loads((FIXTURES / name).read_text(encoding='utf-8')))


SAMPLES = load_fixture('registration-browser.json')['samples']
DEVICE_SAMPLES = load_fixture('registration-device-code.json')['samples']
_CLAIM_SAMPLE = next(
    step['request']['body'] for step in load_fixture('task-start-recovery.json')['steps'] if step['id'] == 'claim-lost'
)
CLAIM_BODY_FIELDS = frozenset(_CLAIM_SAMPLE)


def check_control_request(payload: dict[str, Any]) -> None:
    """Reject a claim body with fields the contract's ClaimBody does not accept."""
    if payload.get('op') != 'tasks.claim':
        return
    body = payload.get('body')
    fields = frozenset(body) if isinstance(body, dict) else None
    if fields != CLAIM_BODY_FIELDS:
        raise AssertionError(
            f'tasks.claim body fields {sorted(fields) if fields is not None else None} '
            f'do not match {sorted(CLAIM_BODY_FIELDS)}'
        )


def _format_time(value: datetime) -> str:
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'


def control_response(payload: dict[str, Any]) -> dict[str, Any]:  # ruff:ignore[complex-structure]
    """Build a contract response for one mock daemon control request."""
    check_control_request(payload)
    op = payload['op']
    request_id = payload['request_id']
    device_id = payload['device_id']
    device_epoch = payload['device_epoch']
    envelope: dict[str, Any] = {
        'protocol_version': 1,
        'op': op,
        'request_id': request_id,
        'device_id': device_id,
        'device_epoch': device_epoch,
    }
    if op == 'session.hello' and payload.get('protocol_version') != 1:
        envelope.update({'ok': False, 'error': {'code': 'incompatible_version', 'retryable': False}})
        return envelope
    if op == 'session.hello':
        envelope.update({
            'ok': True,
            'body': {
                'protocol_version': 1,
                'compatible': True,
                'reason': None,
                'session_id': SAMPLES['session_id'],
                'server_time': _format_time(datetime.now(UTC)),
                'capabilities': ['exec', 'artifacts'],
            },
        })
        return envelope
    envelope['session_id'] = payload.get('session_id')
    if op == 'session.heartbeat':
        envelope.update({
            'ok': True,
            'body': {
                'heartbeat_seq': payload['body']['heartbeat_seq'],
                'accepted': False,
                'server_time': _format_time(datetime.now(UTC)),
            },
        })
    elif op == 'tasks.reconcile':
        # Everything held is known and none of it was asked about.
        decisions = [
            {
                'task_id': task['task_id'],
                'attempt_id': task['attempt_id'],
                'dispatch_gen': task['dispatch_gen'],
                'start_request_id': None,
                'start_decision': 'not_seen',
                'cancel_requested': False,
                'accepted_result_seq': None,
            }
            for task in payload['body']['held']
        ]
        envelope.update({'ok': True, 'body': {'decisions': decisions, 'missing': []}})
    elif op == 'tasks.start':
        envelope.update({'ok': True, 'body': {'granted': True}})
    elif op in ('tasks.progress', 'tasks.result'):
        accepted = {key: payload['body'][key] for key in ('task_id', 'attempt_id', 'dispatch_gen', 'seq')}
        envelope.update({'ok': True, 'body': accepted})
    elif op == 'tasks.claim':
        envelope.update({'ok': True, 'body': {'assignments': [], 'missing': []}})
    elif op == 'artifacts.begin':
        body = payload['body']
        envelope.update({
            'ok': True,
            'body': {
                'artifact_id': body['artifact_id'],
                'upload_id': body['upload_id'],
                'state': 'uploading',
            },
        })
    elif op == 'artifacts.chunk':
        body = payload['body']
        envelope.update({
            'ok': True,
            'body': {
                'artifact_id': body['artifact_id'],
                'upload_id': body['upload_id'],
                'index': body['index'],
            },
        })
    elif op == 'artifacts.finish':
        body = payload['body']
        envelope.update({
            'ok': True,
            'body': {
                'artifact_id': body['artifact_id'],
                'upload_id': body['upload_id'],
                'state': 'complete',
            },
        })
    elif op == 'artifacts.fail':
        body = payload['body']
        envelope.update({
            'ok': True,
            'body': {
                'artifact_id': body['artifact_id'],
                'upload_id': body.get('upload_id'),
                'state': 'failed',
            },
        })
    elif op == 'artifacts.status':
        body = payload['body']
        envelope.update({
            'ok': True,
            'body': {
                'artifact_id': body['artifact_id'],
                'upload_id': None,
                'state': 'pending',
            },
        })
    else:
        envelope.update({'ok': False, 'error': {'code': 'invalid_request', 'retryable': False}})
    return envelope


class FakeController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.prepare_requests: list[dict[str, Any]] = []
        self.prepare_headers: list[dict[str, str]] = []
        self.device_requests: list[dict[str, str]] = []
        self.token_requests: list[dict[str, str]] = []
        self.token_responses: list[tuple[int, dict[str, Any] | Callable[[Any], dict[str, Any]]]] = []
        self.token_headers: list[dict[str, str]] = []
        self.drop_token_response = False
        self.control_requests: list[dict[str, Any]] = []
        self.control_headers: list[dict[str, str]] = []
        self.control_handler: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]] | None = None
        self.prepare_error: tuple[int, dict[str, Any]] | None = None
        self.device_error: tuple[int, dict[str, Any]] | None = None
        self.device_interval = DEVICE_CODE_INTERVAL_SECONDS
        self.device_expires_in = 299
        self.device_value = DEVICE_SAMPLES['device_code']
        self.user_code_value = DEVICE_SAMPLES['user_code']
        self.verification_uri_value = DEVICE_SAMPLES['verification_uri']
        self._server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        self._server.controller = self
        self._server.daemon_threads = True
        self.port = cast('int', self._server.server_address[1])
        self.origin = f'http://127.0.0.1:{self.port}'
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={'poll_interval': 0.05},
            daemon=True,
            name='fake-controller',
        )

    def start(self) -> 'FakeController':
        self._thread.start()
        return self

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=1.0)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def wait_for(self, predicate: 'Callable[[list[dict[str, Any]]], Any]', timeout: float = 5.0) -> bool:
        """Poll until the control requests received so far satisfy ``predicate``."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                snapshot = list(self.control_requests)
            if predicate(snapshot):
                return True
            time.sleep(0.01)
        return False

    def record_prepare(self, payload: dict[str, Any], authorization: str | None) -> None:
        with self._lock:
            self.prepare_requests.append(payload)
            self.prepare_headers.append({} if authorization is None else {'Authorization': authorization})

    def record_token(self, form: dict[str, str]) -> None:
        with self._lock:
            self.token_requests.append(form)

    def record_device(self, form: dict[str, str]) -> None:
        with self._lock:
            self.device_requests.append(form)

    def record_control(self, payload: dict[str, Any], authorization: str | None) -> None:
        with self._lock:
            self.control_requests.append(payload)
            self.control_headers.append({} if authorization is None else {'Authorization': authorization})

    def handle_control(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        check_control_request(payload)
        if self.control_handler is not None:
            return self.control_handler(payload)
        return 200, control_response(payload)

    def prepare_response(self) -> dict[str, Any]:
        expires_at = _format_time(datetime.now(UTC) + timedelta(seconds=300))
        return {
            'controller_id': SAMPLES['controller_id'],
            'registration_request_id': SAMPLES['registration_request_id'],
            'expires_at': expires_at,
            'check_expires_at': expires_at,
        }

    def device_response(self) -> dict[str, Any]:
        return {
            'device_code': self.device_value,
            'user_code': self.user_code_value,
            'verification_uri': self.verification_uri_value,
            'expires_in': self.device_expires_in,
            'interval': self.device_interval,
        }

    def token_response(self) -> dict[str, Any]:
        with self._lock:
            device_id = self.prepare_requests[-1]['device_id'] if self.prepare_requests else SAMPLES['device_id']
        return {
            'controller_id': SAMPLES['controller_id'],
            'account_ref': SAMPLES['account_ref'],
            'device_id': device_id,
            'device_epoch': 8,
            'access_token': SAMPLES['access_token'],
            'token_type': 'Bearer',
            'expires_at': '2027-01-22T01:00:21.000Z',
        }


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server: ThreadingHTTPServer

    def log_message(self, _format: str, *_args: object) -> None:
        """Keep test traffic quiet."""

    def do_POST(self) -> None:
        controller = cast('FakeController', self.server.controller)
        path = urlsplit(self.path).path
        length = int(self.headers.get('Content-Length', '0'))
        body = self.rfile.read(length)
        if path == '/v1/registrations/prepare':
            payload = json.loads(body.decode('utf-8'))
            controller.record_prepare(payload, self.headers.get('Authorization'))
            error = controller.prepare_error
            if error is not None:
                self._respond(error[0], error[1])
            else:
                self._respond(201, controller.prepare_response())
            return
        if path == '/v1/auth/token':
            form = dict(parse_qsl(body.decode('utf-8'), keep_blank_values=True, strict_parsing=True))
            controller.record_token(form)
            if controller.drop_token_response:
                self.close_connection = True
                return
            with controller._lock:
                queued = controller.token_responses.pop(0) if controller.token_responses else None
                headers = controller.token_headers.pop(0) if controller.token_headers else None
            if queued is not None:
                status, payload = queued
                self._respond(status, payload(controller) if callable(payload) else payload, headers=headers)
            else:
                self._respond(200, controller.token_response(), headers=headers)
            return
        if path == '/v1/auth/device':
            form = dict(parse_qsl(body.decode('utf-8'), keep_blank_values=True, strict_parsing=True))
            controller.record_device(form)
            error = controller.device_error
            if error is not None:
                self._respond(*error)
            else:
                self._respond(200, controller.device_response())
            return
        if path == '/v1/control':
            payload = json.loads(body.decode('utf-8'))
            controller.record_control(payload, self.headers.get('Authorization'))
            status, response = controller.handle_control(payload)
            self._respond(status, response)
            return
        self._respond(404, {'error': 'not_found'})

    def _respond(self, status: int, payload: dict[str, Any], *, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json')
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True
