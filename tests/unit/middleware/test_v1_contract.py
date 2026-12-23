"""Unit tests for the PC control contract middleware behavior."""

from __future__ import annotations

import asyncio
import json

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from starlette.types import Message, Receive, Scope, Send


async def _collect(middleware: Any, scope: dict[str, Any], body: bytes = b'') -> list[Message]:
    sent: list[Message] = []

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return {'type': 'http.request', 'body': body, 'more_body': False}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    await middleware(scope, receive, send)
    return sent


def _status_and_body(sent: list[Message]) -> tuple[int, bytes]:
    status = next(message['status'] for message in sent if message['type'] == 'http.response.start')
    body = b''.join(message.get('body', b'') for message in sent if message['type'] == 'http.response.body')
    return status, body


@pytest.mark.parametrize('state', ['admin_required', 'unavailable'])
async def test_entry_gate_returns_the_plain_error_for_v1_while_not_ready(state: str) -> None:
    """Gate PC control requests with 503 unavailable instead of the console contract error."""
    from backend.middleware.entry_gate_middleware import EntryGateMiddleware

    app = AsyncMock()
    middleware = EntryGateMiddleware(
        app,
        read_state=AsyncMock(return_value=state),
        admin_page='admin',
        unavailable_page='unavailable',
        help_page=None,
    )

    sent = await _collect(middleware, {'type': 'http', 'method': 'POST', 'path': '/v1/auth/token', 'headers': []})

    status, body = _status_and_body(sent)
    assert status == 503
    assert json.loads(body) == {'error': {'code': 'unavailable', 'retryable': True}}
    headers = dict(next(message['headers'] for message in sent if message['type'] == 'http.response.start'))
    assert headers[b'cache-control'] == b'no-store'
    app.assert_not_called()


@pytest.mark.parametrize('state', ['admin_required', 'unavailable'])
async def test_entry_gate_denies_v1_websockets_with_a_503_response(state: str) -> None:
    """Apply the entry gate to WebSocket upgrades and preserve the 503 plain error."""
    from backend.middleware.entry_gate_middleware import EntryGateMiddleware

    app = AsyncMock()
    middleware = EntryGateMiddleware(
        app,
        read_state=AsyncMock(return_value=state),
        admin_page='admin',
        unavailable_page='unavailable',
        help_page=None,
    )
    sent: list[Message] = []

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return {'type': 'websocket.connect'}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    scope = {
        'type': 'websocket',
        'path': '/v1/control',
        'headers': [],
        'extensions': {'websocket.http.response': {}},
    }
    await middleware(scope, receive, send)

    assert sent[0]['type'] == 'websocket.http.response.start'
    assert sent[0]['status'] == 503
    assert json.loads(sent[1]['body']) == {'error': {'code': 'unavailable', 'retryable': True}}
    app.assert_not_called()


async def test_entry_gate_delegates_a_ready_v1_websocket() -> None:
    """Let a ready PC control WebSocket reach the application."""
    from backend.middleware.entry_gate_middleware import EntryGateMiddleware

    delegate = AsyncMock()
    middleware = EntryGateMiddleware(
        delegate,
        read_state=AsyncMock(return_value='ready'),
        admin_page='admin',
        unavailable_page='unavailable',
        help_page=None,
    )
    sent: list[Message] = []

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return {'type': 'websocket.connect'}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    await middleware({'type': 'websocket', 'path': '/v1/control', 'headers': []}, receive, send)

    delegate.assert_awaited_once()


async def test_contract_cache_marks_every_v1_response_no_store() -> None:
    """Add no-store even to a v1 response that did not match a route."""
    from backend.middleware.contract_cache_middleware import ContractCacheMiddleware

    async def not_found(scope: Scope, receive: Receive, send: Send) -> None:
        await send({'type': 'http.response.start', 'status': 404, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'{}'})

    middleware = ContractCacheMiddleware(not_found, prefixes=('/api/v1/console', '/v1'))
    sent = await _collect(middleware, {'type': 'http', 'method': 'GET', 'path': '/v1/missing', 'headers': []})

    headers = dict(next(message['headers'] for message in sent if message['type'] == 'http.response.start'))
    assert headers[b'cache-control'] == b'no-store'


async def test_body_limit_refuses_v1_with_the_plain_invalid_request_error() -> None:
    """Translate an oversized PC request into the 413 plain error envelope."""
    from backend.middleware.body_limit_middleware import RequestBodyLimitMiddleware

    middleware = RequestBodyLimitMiddleware(
        AsyncMock(),
        path_limits={'/v1/auth/token': 4},
        contract_prefixes=('/api/v1/console', '/v1'),
    )
    sent = await _collect(
        middleware,
        {
            'type': 'http',
            'method': 'POST',
            'path': '/v1/auth/token',
            'headers': [(b'content-length', b'5')],
        },
    )

    status, body = _status_and_body(sent)
    assert status == 413
    assert json.loads(body) == {'error': {'code': 'invalid_request', 'retryable': False}}
    headers = dict(next(message['headers'] for message in sent if message['type'] == 'http.response.start'))
    assert headers[b'cache-control'] == b'no-store'


async def test_concurrency_refusal_uses_the_plain_error_for_v1() -> None:
    """Return 503 unavailable, not the console envelope, when PC control is busy."""
    from backend.middleware.concurrency_limit_middleware import RequestConcurrencyLimitMiddleware

    class GatedApp:
        def __init__(self) -> None:
            self.release = asyncio.Event()
            self.entered = asyncio.Event()

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            self.entered.set()
            await self.release.wait()
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'ok'})

    app = GatedApp()
    middleware = RequestConcurrencyLimitMiddleware(
        app,
        limit=1,
        external_io_limit=1,
        queue_limit=0,
        queue_timeout=5,
        external_io_paths=[],
        uncapped_paths=[],
    )

    async def request(path: str) -> list[Message]:
        return await _collect(middleware, {'type': 'http', 'method': 'POST', 'path': path, 'headers': []})

    holder = asyncio.create_task(request('/v1/registrations/prepare'))
    await asyncio.wait_for(app.entered.wait(), timeout=5)
    try:
        refused = await request('/v1/auth/token')
        status, body = _status_and_body(refused)
        assert status == 503
        assert json.loads(body) == {'error': {'code': 'unavailable', 'retryable': True}}
    finally:
        app.release.set()
        await holder


async def test_body_limit_closes_an_oversized_v1_websocket_frame_with_1009() -> None:
    """Apply the control body byte limit to WebSocket text frames as well."""
    from backend.middleware.body_limit_middleware import RequestBodyLimitMiddleware

    class FrameApp:
        def __init__(self) -> None:
            self.seen: list[Message] = []

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            while True:
                message = await receive()
                self.seen.append(message)
                if message['type'] == 'websocket.disconnect':
                    return

    app = FrameApp()
    middleware = RequestBodyLimitMiddleware(
        app,
        path_limits={'/v1/control': 8},
        contract_prefixes=('/api/v1/console', '/v1'),
    )
    incoming = [
        {'type': 'websocket.connect'},
        {'type': 'websocket.receive', 'text': 'x' * 9},
    ]
    sent: list[Message] = []

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return incoming.pop(0)

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    await middleware(
        {
            'type': 'websocket',
            'path': '/v1/control',
            'headers': [],
            'extensions': {'websocket.http.response': {}},
        },
        receive,
        send,
    )

    assert sent == [{'type': 'websocket.close', 'code': 1009}]
    assert app.seen[-1] == {'type': 'websocket.disconnect', 'code': 1009}
    assert all(message['type'] != 'websocket.receive' for message in app.seen)


async def test_websocket_limit_is_separate_from_http_requests() -> None:
    """Cap open WebSockets separately without taking HTTP slots; closing frees a slot."""
    from backend.middleware.concurrency_limit_middleware import RequestConcurrencyLimitMiddleware

    class WebSocketApp:
        def __init__(self) -> None:
            self.release = asyncio.Event()
            self.entered = asyncio.Event()
            self.calls: list[str] = []

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            self.calls.append(scope['type'])
            if scope['type'] == 'websocket':
                self.entered.set()
                await self.release.wait()
                await send({'type': 'websocket.accept'})
                await send({'type': 'websocket.close', 'code': 1000})
            else:
                await send({'type': 'http.response.start', 'status': 200, 'headers': []})
                await send({'type': 'http.response.body', 'body': b'ok'})

    app = WebSocketApp()
    middleware = RequestConcurrencyLimitMiddleware(
        app,
        limit=1,
        external_io_limit=1,
        queue_limit=0,
        queue_timeout=5,
        external_io_paths=[],
        uncapped_paths=[],
        websocket_limit=1,
    )

    async def connect() -> list[Message]:
        sent: list[Message] = []

        async def receive() -> Message:  # ruff:ignore[unused-async]
            return {'type': 'websocket.connect'}

        async def send(message: Message) -> None:  # ruff:ignore[unused-async]
            sent.append(message)

        await middleware(
            {
                'type': 'websocket',
                'path': '/v1/control',
                'headers': [],
                'extensions': {'websocket.http.response': {}},
            },
            receive,
            send,
        )
        return sent

    holder = asyncio.create_task(connect())
    await asyncio.wait_for(app.entered.wait(), timeout=5)
    try:
        http_sent = await _collect(middleware, {'type': 'http', 'method': 'GET', 'path': '/v1/control', 'headers': []})
        status, body = _status_and_body(http_sent)
        assert status == 200
        assert body == b'ok'

        refused = await connect()
        assert refused[0]['type'] == 'websocket.http.response.start'
        assert refused[0]['status'] == 503
        assert json.loads(refused[1]['body']) == {'error': {'code': 'unavailable', 'retryable': True}}
        headers = dict(refused[0]['headers'])
        assert headers[b'cache-control'] == b'no-store'
        assert app.calls == ['websocket', 'http']
    finally:
        app.release.set()
        held = await holder
    assert held[0]['type'] == 'websocket.accept'

    reopened = await connect()
    assert reopened[0]['type'] == 'websocket.accept'
    assert app.calls == ['websocket', 'http', 'websocket']
