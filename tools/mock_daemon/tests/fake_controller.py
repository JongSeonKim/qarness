"""Fake controller replaying daemon example responses for mock daemon tests."""

import json
import threading

from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self, cast
from urllib.parse import parse_qsl, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / 'tests' / 'fixtures' / 'daemon'


def load_fixture(name: str) -> dict[str, Any]:
    return cast('dict[str, Any]', json.loads((FIXTURES / name).read_text(encoding='utf-8')))


SAMPLES = load_fixture('registration-browser.json')['samples']


def _format_time(value: datetime) -> str:
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'


class FakeController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.prepare_requests: list[dict[str, Any]] = []
        self.token_requests: list[dict[str, str]] = []
        self.prepare_error: tuple[int, dict[str, Any]] | None = None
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

    def record_prepare(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self.prepare_requests.append(payload)

    def record_token(self, form: dict[str, str]) -> None:
        with self._lock:
            self.token_requests.append(form)

    def prepare_response(self) -> dict[str, Any]:
        expires_at = _format_time(datetime.now(UTC) + timedelta(seconds=300))
        return {
            'controller_id': SAMPLES['controller_id'],
            'registration_request_id': SAMPLES['registration_request_id'],
            'expires_at': expires_at,
            'check_expires_at': expires_at,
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
            controller.record_prepare(payload)
            error = controller.prepare_error
            if error is not None:
                self._respond(error[0], error[1])
            else:
                self._respond(201, controller.prepare_response())
            return
        if path == '/v1/auth/token':
            form = dict(parse_qsl(body.decode('utf-8'), keep_blank_values=True, strict_parsing=True))
            controller.record_token(form)
            self._respond(200, controller.token_response())
            return
        self._respond(404, {'error': 'not_found'})

    def _respond(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True
