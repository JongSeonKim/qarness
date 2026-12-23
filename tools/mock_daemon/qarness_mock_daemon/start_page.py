"""Local browser start page that posts the authorize form to the controller."""

import html
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self, cast
from urllib.parse import urlsplit


class _StartServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], *, page: str) -> None:
        self.page = page
        super().__init__(address, _StartHandler)

    def close(self) -> None:
        self.shutdown()
        self.server_close()


class _StartHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server: _StartServer

    def log_message(self, _format: str, *_args: object) -> None:
        """Keep local login details out of logs."""

    def do_GET(self) -> None:
        self._serve(include_body=True)

    def do_HEAD(self) -> None:
        self._serve(include_body=False)

    def _serve(self, *, include_body: bool) -> None:
        parsed = urlsplit(self.path)
        if parsed.path not in ('/', '/start'):
            self._respond(404, b'Not Found', include_body=include_body)
            return
        self._respond(200, self.server.page.encode('utf-8'), include_body=include_body)

    def _respond(self, status: int, body: bytes, *, include_body: bool) -> None:
        self.send_response(status)
        for name, value in (
            ('Cache-Control', 'no-store'),
            ('Referrer-Policy', 'no-referrer'),
            ('X-Content-Type-Options', 'nosniff'),
        ):
            self.send_header(name, value)
        media = 'text/html; charset=utf-8' if status == 200 else 'text/plain; charset=utf-8'
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        if include_body:
            self.wfile.write(body)
        self.wfile.flush()
        self.close_connection = True


def render_start_page(
    *,
    controller_origin: str,
    registration_request_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    fields = {
        'registration_request_id': registration_request_id,
        'response_type': 'code',
        'client_id': 'agent-daemon',
        'redirect_uri': redirect_uri,
        'response_mode': 'form_post',
        'state': state,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
    }
    inputs = '\n'.join(
        f'<input type="hidden" name="{html.escape(name, quote=True)}" value="{html.escape(value, quote=True)}">'
        for name, value in fields.items()
    )
    action = html.escape(f'{controller_origin}/v1/auth/authorize', quote=True)
    return (
        '<!doctype html>\n'
        '<html lang="ko">\n'
        '<head><meta charset="utf-8"><title>qarness 연결</title></head>\n'
        '<body>\n'
        f'<form id="authorize" method="post" action="{action}">\n'
        f'{inputs}\n'
        '<noscript><button type="submit">연결 계속</button></noscript>\n'
        '</form>\n'
        '<script>document.getElementById("authorize").submit();</script>\n'
        '</body>\n'
        '</html>\n'
    )


class StartPageServer:
    """Serve the local start form until the mock daemon finishes the flow."""

    def __init__(self, *, page: str, port: int = 0) -> None:
        self._server = _StartServer(('127.0.0.1', port), page=page)
        self.port = cast('int', self._server.server_address[1])
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}/'

    def start(self) -> 'StartPageServer':
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={'poll_interval': 0.05},
            daemon=True,
            name='mock-daemon-start-page',
        )
        self._thread.start()
        return self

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
