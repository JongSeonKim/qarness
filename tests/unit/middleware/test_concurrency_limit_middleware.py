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
_OVERFLOW_PATH = '/api/v1/example/overflow'
_EXTERNAL_IO_PATH = '/api/v1/example/items/{post_id}/images/{image_id}'
_HELD_IO_PATH = '/api/v1/example/items/7/images/3'
_OTHER_IO_PATH = '/api/v1/example/items/8/images/4'
_UNCAPPED_PATH = '/api/v1/example/stream'


class _GatedApp:
    """ASGI test application that parks requests to the held path until released."""

    def __init__(self, *held_paths: str) -> None:
        self.calls: list[str] = []
        self.entered = {path: asyncio.Event() for path in held_paths or (_HELD_PATH,)}
        self.release = asyncio.Event()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.calls.append(scope.get('path', scope['type']))
        if scope['type'] != 'http':
            return
        if entered := self.entered.get(scope['path']):
            entered.set()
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


async def _hold_the_slot(middleware: Any, app: _GatedApp, *, path: str = _HELD_PATH) -> asyncio.Task[list[Message]]:
    holder = asyncio.create_task(_request(middleware, path))
    await asyncio.wait_for(app.entered[path].wait(), timeout=5)
    return holder


async def test_a_full_class_with_a_full_queue_refuses_without_running_the_request() -> None:
    """Refuse the overflow request once both the slot and the queue are occupied."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=1)
    holder = await _hold_the_slot(middleware, app)
    waiting = asyncio.create_task(_request(middleware, _PATH))
    try:
        await asyncio.sleep(0)
        assert not waiting.done()

        sent = await _request(middleware, _OVERFLOW_PATH)

        assert app.calls == [_HELD_PATH]
        assert sent[0]['status'] == 503
        headers = dict(sent[0]['headers'])
        assert headers[b'retry-after'] == b'1'
        assert headers[b'cache-control'] == b'no-store'
    finally:
        app.release.set()
        responses = await asyncio.gather(holder, waiting)

    assert [response[0]['status'] for response in responses] == [200, 200]
    assert app.calls == [_HELD_PATH, _PATH]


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

    health = await _request(middleware, '/health')
    ready = await _request(middleware, '/ready')
    uncapped = await _request(middleware, _UNCAPPED_PATH)
    await middleware({'type': 'lifespan'}, None, None)

    app.release.set()
    await holder
    assert health[0]['status'] == ready[0]['status'] == 200
    assert uncapped[0]['status'] == 200
    assert app.calls == [_HELD_PATH, '/health', '/ready', _UNCAPPED_PATH, 'lifespan']


async def test_a_request_that_raises_gives_its_slot_back() -> None:
    """Verify an admitted request ending in an exception frees its slot for the next request."""
    app = _GatedApp()
    middleware = _middleware(app, queue_limit=0)

    with pytest.raises(RuntimeError, match='route failed'):
        await _request(middleware, _BROKEN_PATH)
    sent = await _request(middleware, _PATH)

    assert sent[0]['status'] == 200


async def test_external_io_routes_have_their_own_capacity() -> None:
    """Admit one I/O request while defaults are full, then refuse further I/O until it completes."""
    app = _GatedApp(_HELD_PATH, _HELD_IO_PATH)
    middleware = _middleware(app, queue_limit=0)
    holder = await _hold_the_slot(middleware, app)
    try:
        io_holder = await _hold_the_slot(middleware, app, path=_HELD_IO_PATH)
        try:
            sent = await _request(middleware, _OTHER_IO_PATH)

            assert sent[0]['status'] == 503
            assert app.calls == [_HELD_PATH, _HELD_IO_PATH]
        finally:
            app.release.set()
            await io_holder
    finally:
        app.release.set()
        await holder

    assert (await _request(middleware, _OTHER_IO_PATH))[0]['status'] == 200
