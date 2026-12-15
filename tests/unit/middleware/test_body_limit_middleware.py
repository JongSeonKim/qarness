"""Unit tests for RequestBodyLimitMiddleware at the ASGI layer.

Exercises the middleware directly via ASGI message streams to verify oversized
request bodies are terminated before reaching the wrapped application.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from starlette.types import Message, Receive, Scope, Send

_LIMITED_PATH = '/api/v1/example/items/image-uploads'
_LIMIT = 1024


def _scope(path: str = _LIMITED_PATH, *, content_length: int | None = None) -> dict[str, Any]:
    headers = [(b'content-type', b'multipart/form-data; boundary=x')]
    if content_length is not None:
        headers.append((b'content-length', str(content_length).encode()))
    return {'type': 'http', 'method': 'POST', 'path': path, 'headers': headers}


class _RecordingApp:
    """ASGI test application that buffers request body chunks and records execution state."""

    def __init__(self) -> None:
        self.received = bytearray()
        self.called = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.called = True
        while True:
            message = await receive()
            if message['type'] != 'http.request':
                break
            self.received += message.get('body', b'')
            if not message.get('more_body', False):
                break
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'ok'})


def _body_stream(*chunks: bytes) -> Receive:
    queue = list(chunks)

    async def receive() -> Message:  # ruff:ignore[unused-async]
        body = queue.pop(0)
        return {'type': 'http.request', 'body': body, 'more_body': bool(queue)}

    return receive


async def _collect(middleware: Any, scope: dict[str, Any], receive: Receive) -> list[Message]:
    sent: list[Message] = []

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    await middleware(scope, receive, send)
    return sent


def _middleware(app: Any) -> Any:
    from backend.middleware.body_limit_middleware import RequestBodyLimitMiddleware

    return RequestBodyLimitMiddleware(app, path_limits={_LIMITED_PATH: _LIMIT})


async def test_a_body_within_the_limit_reaches_the_application() -> None:
    """Verify request within body limit is forwarded completely to the application."""
    app = _RecordingApp()

    sent = await _collect(_middleware(app), _scope(content_length=_LIMIT), _body_stream(b'a' * 512, b'b' * 512))

    assert app.received == b'a' * 512 + b'b' * 512
    assert sent[0]['status'] == 200


async def test_an_honestly_declared_oversized_body_is_refused_without_being_read() -> None:
    """Verify request exceeding limit via declared Content-Length is rejected without reading body."""
    app = _RecordingApp()

    async def never_called() -> Message:  # ruff:ignore[unused-async]
        raise AssertionError('the body must not be read once the declared length is over the limit')

    sent = await _collect(_middleware(app), _scope(content_length=_LIMIT + 1), never_called)

    assert app.called is False
    assert sent[0]['status'] == 413


async def test_a_forged_content_length_does_not_get_the_body_through() -> None:
    """Verify request exceeding limit during streaming is rejected even if Content-Length was understated."""
    app = _RecordingApp()

    sent = await _collect(
        _middleware(app),
        _scope(content_length=10),
        _body_stream(b'x' * 900, b'y' * 900),
    )

    assert sent[0]['status'] == 413
    # Verify app received only chunks prior to tripping the limit.
    assert len(app.received) < _LIMIT + 900


async def test_a_chunked_body_with_no_content_length_is_still_bounded() -> None:
    """Verify chunked transfer without Content-Length is rejected when stream passes limit."""
    app = _RecordingApp()

    sent = await _collect(_middleware(app), _scope(), _body_stream(*[b'z' * 256] * 8))

    assert sent[0]['status'] == 413


async def test_the_refusal_carries_the_project_error_envelope() -> None:
    """Verify 413 response adheres to standard API error envelope format."""

    sent = await _collect(_middleware(_RecordingApp()), _scope(content_length=_LIMIT + 1), _body_stream(b''))

    import json

    body = json.loads(sent[1]['body'])
    assert body == {
        'code': 413,
        'msg': 'Request body is too large. Please reduce the file size and try again',
        'success': False,
        'data': None,
    }


async def test_an_unlimited_path_is_left_alone() -> None:
    """Verify paths without registered limit are passed through unrestricted."""
    app = _RecordingApp()

    sent = await _collect(_middleware(app), _scope('/api/v1/other/unregistered'), _body_stream(b'q' * (_LIMIT * 4)))

    assert app.received == b'q' * (_LIMIT * 4)
    assert sent[0]['status'] == 200


@pytest.mark.parametrize('scope_type', ['websocket', 'lifespan'])
async def test_non_http_scopes_pass_straight_through(scope_type: str) -> None:
    """Verify non-HTTP ASGI scopes bypass body limit enforcement."""
    app = _RecordingApp()
    scope = {'type': scope_type, 'path': _LIMITED_PATH, 'headers': []}

    await _collect(_middleware(app), scope, _body_stream(b''))

    assert app.called is True


def test_a_route_declares_its_own_limit_and_the_collector_reads_it_back() -> None:
    """Verify collect_path_limits extracts configured limits from router dependencies."""
    from fastapi import APIRouter, Depends

    from backend.middleware.body_limit_middleware import RequestBodyLimit, collect_path_limits

    leaf = APIRouter()

    @leaf.post('/image-uploads', dependencies=[Depends(RequestBodyLimit(_LIMIT))])
    async def limited() -> None: ...

    @leaf.get('/{item_id}')
    async def unlimited(item_id: int) -> None: ...

    inner = APIRouter(prefix='/example')
    inner.include_router(leaf, prefix='/items')
    outer = APIRouter(prefix='/api/v1')
    outer.include_router(inner)

    assert collect_path_limits(outer) == {'/api/v1/example/items/image-uploads': _LIMIT}
