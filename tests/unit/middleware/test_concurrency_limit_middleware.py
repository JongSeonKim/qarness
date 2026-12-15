"""Unit tests for RequestConcurrencyLimitMiddleware at the ASGI layer.

Each case holds a class's only slot with a request parked inside the wrapped
application, then sends the request under test and inspects what it got back.
"""

from __future__ import annotations

import asyncio

from typing import TYPE_CHECKING, Any

import pytest

pytestmark = pytest.mark.unit

if TYPE_CHECKING:
    from starlette.types import Message, Receive, Scope, Send

_HELD_PATH = '/api/v1/example/held'
_BROKEN_PATH = '/api/v1/example/broken'
_PATH = '/api/v1/example/points/balance'
_EXTERNAL_IO_PATH = '/api/v1/example/items/{post_id}/images/{image_id}'
_UNCAPPED_PATH = '/api/v1/example/stream'


class _GatedApp:
    """ASGI test application that parks requests to the held path until released."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.calls.append(scope.get('path', scope['type']))
        if scope['type'] != 'http':
            return
        if scope['path'] == _HELD_PATH:
            self.entered.set()
            await self.release.wait()
        if scope['path'] == _BROKEN_PATH:
            raise RuntimeError('route failed')
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'ok'})


def _middleware(app: Any, *, queue_limit: int = 0, queue_timeout: float = 5.0) -> Any:
    from backend.middleware.concurrency_limit_middleware import RequestConcurrencyLimitMiddleware

    return RequestConcurrencyLimitMiddleware(
        app,
        limit=1,
        external_io_limit=1,
        queue_limit=queue_limit,
        queue_timeout=queue_timeout,
        external_io_paths=[_EXTERNAL_IO_PATH],
        uncapped_paths=[_UNCAPPED_PATH],
    )


async def _request(middleware: Any, path: str) -> list[Message]:
    sent: list[Message] = []

    async def receive() -> Message:  # ruff:ignore[unused-async]
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message: Message) -> None:  # ruff:ignore[unused-async]
        sent.append(message)

    await middleware({'type': 'http', 'method': 'GET', 'path': path, 'headers': []}, receive, send)
    return sent


async def _hold_the_slot(middleware: Any, app: _GatedApp) -> asyncio.Task[list[Message]]:
    holder = asyncio.create_task(_request(middleware, _HELD_PATH))
    await app.entered.wait()
    return holder


async def test_a_full_class_with_a_full_queue_refuses_without_running_the_request() -> None:
    """Verify the refusal is 503 with Retry-After, no-store, and the failure envelope, and the app never sees it."""
    from msgspec import json

    app = _GatedApp()
    middleware = _middleware(app, queue_limit=0)
    holder = await _hold_the_slot(middleware, app)

    sent = await _request(middleware, _PATH)

    app.release.set()
    await holder
    assert app.calls == [_HELD_PATH]
    start, body = sent
    assert start['status'] == 503
    headers = dict(start['headers'])
    assert headers[b'retry-after'] == b'1'
    assert headers[b'cache-control'] == b'no-store'
    assert headers[b'content-type'] == b'application/json'
    assert json.decode(body['body']) == {
        'code': 503,
        'msg': 'The server is busy and did not process the request. Please try again shortly',
        'success': False,
        'data': None,
    }


async def test_a_request_waiting_past_the_queue_timeout_is_refused() -> None:
    """Verify a queued request that gets no slot within the wait limit is refused without running."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=10, queue_timeout=0.05)
    holder = await _hold_the_slot(middleware, app)

    sent = await _request(middleware, _PATH)

    app.release.set()
    await holder
    assert sent[0]['status'] == 503
    assert app.calls == [_HELD_PATH]


async def test_a_queued_request_runs_once_the_slot_is_returned() -> None:
    """Verify a request that finds the class full waits for the slot instead of failing."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=1)
    holder = await _hold_the_slot(middleware, app)

    waiting = asyncio.create_task(_request(middleware, _PATH))
    await asyncio.sleep(0)
    assert not waiting.done()
    app.release.set()

    assert (await holder)[0]['status'] == 200
    assert (await waiting)[0]['status'] == 200
    assert app.calls == [_HELD_PATH, _PATH]


async def test_probes_lifespan_and_uncapped_routes_pass_a_full_class() -> None:
    """Verify health probes, lifespan, and routes marked uncapped neither wait for nor take a slot."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=0)
    holder = await _hold_the_slot(middleware, app)

    probe = await _request(middleware, '/health')
    uncapped = await _request(middleware, _UNCAPPED_PATH)
    await middleware({'type': 'lifespan'}, None, None)

    app.release.set()
    await holder
    assert probe[0]['status'] == 200
    assert uncapped[0]['status'] == 200
    assert app.calls == [_HELD_PATH, '/health', _UNCAPPED_PATH, 'lifespan']


async def test_a_request_that_raises_gives_its_slot_back() -> None:
    """Verify an admitted request ending in an exception frees its slot for the next request."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=0)

    with pytest.raises(RuntimeError, match='route failed'):
        await _request(middleware, _BROKEN_PATH)
    sent = await _request(middleware, _PATH)

    assert sent[0]['status'] == 200


async def test_external_io_routes_do_not_wait_for_the_default_class() -> None:
    """Verify a route marked as waiting on an external service runs while the default class is full."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=0)
    holder = await _hold_the_slot(middleware, app)

    sent = await _request(middleware, '/api/v1/example/items/7/images/3')

    app.release.set()
    await holder
    assert sent[0]['status'] == 200
