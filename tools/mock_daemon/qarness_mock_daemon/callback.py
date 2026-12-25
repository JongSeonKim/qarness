"""Loopback callback listener implementing the PC control callback rules."""

import threading
import time

from dataclasses import dataclass
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self, cast
from urllib.parse import parse_qsl, quote, urlsplit

from qarness_mock_daemon.constants import (
    CALLBACK_HEADERS,
    CALLBACK_MAX_BODY_BYTES,
    CALLBACK_PATH,
    CALLBACK_REFUSED_TEXT,
)

_FORM_MEDIA = 'application/x-www-form-urlencoded'
_PLAIN_MEDIA = 'text/plain; charset=utf-8'


@dataclass(frozen=True, slots=True)
class CallbackOutcome:
    code: str | None = None
    error: str | None = None


class _CallbackServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        controller_origin: str,
        request_id: str,
        expected_state: str,
    ) -> None:
        self.controller_origin = controller_origin
        self.request_id = request_id
        self.expected_state = expected_state
        self.outcome: CallbackOutcome | None = None
        self.accepted = threading.Event()
        self._outcome_lock = threading.Lock()
        super().__init__(address, _CallbackHandler)

    def close(self) -> None:
        self.shutdown()
        self.server_close()

    def location(self) -> str:
        return f'{self.controller_origin}/daemon/connect?request={quote(self.request_id, safe="")}'


class _CallbackHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server: _CallbackServer

    def log_message(self, _format: str, *_args: object) -> None:
        """Keep callback values, including rejected input, out of logs."""

    def do_POST(self) -> None:
        self._handle('POST')

    def do_GET(self) -> None:
        self._handle('GET')

    def do_HEAD(self) -> None:
        self._handle('HEAD')

    def do_PUT(self) -> None:
        self._handle('PUT')

    def do_PATCH(self) -> None:
        self._handle('PATCH')

    def do_DELETE(self) -> None:
        self._handle('DELETE')

    def do_OPTIONS(self) -> None:
        self._handle('OPTIONS')

    def _handle(self, method: str) -> None:
        parsed = urlsplit(self.path)
        if parsed.path != CALLBACK_PATH:
            self._send(404, b'Not Found')
            return
        if method != 'POST' or parsed.query:
            self._refuse()
            return
        if not self._valid_headers():
            self._refuse()
            return
        form = self._read_form()
        if form is None:
            self._refuse()
            return
        parsed_form = self._parse_callback_form(form)
        if parsed_form is None:
            self._refuse()
            return
        code, error, state = parsed_form
        if not compare_digest(state.encode('utf-8'), self.server.expected_state.encode('utf-8')):
            self._refuse()
            return
        first = False
        with self.server._outcome_lock:
            if self.server.outcome is None:
                self.server.outcome = CallbackOutcome(code=code, error=error)
                first = True
        try:
            self._send(303, b'', location=self.server.location())
        except OSError:
            self.close_connection = True
        finally:
            if first:
                self.server.accepted.set()

    def _valid_headers(self) -> bool:
        expected_host = f'127.0.0.1:{self.server.server_address[1]}'
        hosts = self.headers.get_all('Host') or []
        if len(hosts) != 1 or hosts[0].strip().lower() != expected_host:
            return False
        origins = self.headers.get_all('Origin') or []
        allowed_origins = {self.server.controller_origin.lower(), 'null'}
        if origins and (len(origins) != 1 or origins[0].strip().lower() not in allowed_origins):
            return False
        content_types = self.headers.get_all('Content-Type') or []
        if len(content_types) != 1 or content_types[0].partition(';')[0].strip().lower() != _FORM_MEDIA:
            return False
        return not self.headers.get_all('Transfer-Encoding')

    def _read_form(self) -> bytes | None:
        lengths = self.headers.get_all('Content-Length') or []
        if len(lengths) != 1:
            return None
        try:
            length = int(lengths[0].strip())
        except ValueError:
            return None
        if length < 0 or length > CALLBACK_MAX_BODY_BYTES:
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            return None
        return body

    @staticmethod
    def _parse_callback_form(body: bytes) -> tuple[str | None, str | None, str] | None:
        try:
            text = body.decode('utf-8')
            pairs = parse_qsl(text, keep_blank_values=True, strict_parsing=True)
        except (UnicodeDecodeError, ValueError):
            return None
        keys = [key for key, _value in pairs]
        if len(keys) != len(set(keys)):
            return None
        values = dict(pairs)
        if set(values) == {'code', 'state'}:
            code = values['code']
            state = values['state']
            return (code, None, state) if code and state else None
        if set(values) == {'error', 'state'}:
            error = values['error']
            state = values['state']
            return (None, error, state) if error == 'access_denied' and state else None
        return None

    def _refuse(self) -> None:
        self._send(400, CALLBACK_REFUSED_TEXT.encode('utf-8'))

    def _send(self, status: int, body: bytes, *, location: str | None = None) -> None:
        self.send_response(status)
        for name, value in CALLBACK_HEADERS.items():
            self.send_header(name, value)
        if status in (400, 404):
            self.send_header('Content-Type', _PLAIN_MEDIA)
        self.send_header('Content-Length', str(len(body)))
        if location is not None:
            self.send_header('Location', location)
        self.send_header('Connection', 'close')
        self.end_headers()
        if body and self.command != 'HEAD':
            self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True


class CallbackListener:
    """Run one local callback listener until success, expiry or close."""

    def __init__(
        self,
        *,
        controller_origin: str,
        request_id: str,
        expected_state: str,
        port: int = 0,
    ) -> None:
        self._server = _CallbackServer(
            ('127.0.0.1', port),
            controller_origin=controller_origin,
            request_id=request_id,
            expected_state=expected_state,
        )
        self.port = cast('int', self._server.server_address[1])
        self._thread: threading.Thread | None = None

    def start(self) -> 'CallbackListener':
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={'poll_interval': 0.05},
            daemon=True,
            name='mock-daemon-callback',
        )
        self._thread.start()
        return self

    def wait(self, timeout: float, stop_event: threading.Event | None = None) -> CallbackOutcome | None:
        """Return the callback, or ``None`` when the time is up or ``stop_event`` is set first."""
        deadline = time.monotonic() + timeout
        while True:
            remaining = max(0.0, deadline - time.monotonic())
            if self._server.accepted.wait(timeout=remaining if stop_event is None else min(remaining, 0.1)):
                return self._server.outcome
            if remaining <= 0 or (stop_event is not None and stop_event.is_set()):
                return None

    def close(self) -> None:
        try:
            self._server.close()
        finally:
            if self._thread is not None:
                self._thread.join(timeout=1.0)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc_info: object) -> None:
        self.close()
