"""ASGI middleware capping the HTTP requests one worker runs at once.

granian's ``--backpressure`` caps connections, not requests: behind nginx keepalive
idle pooled connections hold its permits, and connections past it wait in the
kernel accept queue with no time limit. This middleware counts requests instead.
Past the cap a request waits, first come first served, for a slot; when the wait
queue is full or the wait outlasts its limit, the request is refused with 503
before the application sees it, so a refused request never ran and is safe to
send again.

Routes that hold their slot while waiting on an external service (object storage)
declare ``ExternalIoRoute`` and get a class of their own, so a slow
dependency fills only that class. WebSocket connections have a separate cap of
their own for the life of the connection, so they never take HTTP request slots.
Lifespan, the health probes, and routes declaring ``UncappedRoute`` are never counted.
"""

from __future__ import annotations

import asyncio
import time

from typing import TYPE_CHECKING

from fastapi import params
from fastapi.routing import iter_route_contexts
from msgspec import json
from starlette.routing import compile_path

from backend.common.log import log
from backend.common.response.response_code import StandardResponseCode
from backend.common.response.response_schema import error_envelope
from backend.core.path_conf import PROBE_REQUEST_PATHS
from backend.middleware.contract_cache_middleware import uses_v1_contract

if TYPE_CHECKING:
    from collections.abc import Collection

    from fastapi import APIRouter
    from starlette.types import ASGIApp, Receive, Scope, Send

_RETRY_AFTER_SECONDS = 1
# Seconds between the warnings a busy class logs; quiet intervals log nothing.
_REPORT_INTERVAL_SECONDS = 10.0


class ExternalIoRoute:
    """Route dependency marker placing the endpoint in the external I/O concurrency class.

    Inspected at startup by ``collect_external_io_paths``. No-op during request execution.
    """

    async def __call__(self) -> None:
        # A coroutine so FastAPI does not hop to the threadpool for a no-op.
        return None


class UncappedRoute:
    """Route dependency marker leaving the endpoint outside every concurrency class.

    For a page the browser opens itself, where a 503 JSON body would be the page.
    Inspected at startup by ``collect_uncapped_paths``. No-op during request execution.
    """

    async def __call__(self) -> None:
        # A coroutine so FastAPI does not hop to the threadpool for a no-op.
        return None


def _collect_marked_paths(router: APIRouter, marker: type) -> frozenset[str]:
    paths: set[str] = set()
    for context in iter_route_contexts(router.routes):
        if context.path is None:
            continue
        for dependency in getattr(context, 'dependencies', ()):
            if isinstance(dependency, params.Depends) and isinstance(dependency.dependency, marker):
                paths.add(context.path)
    return frozenset(paths)


def collect_external_io_paths(router: APIRouter) -> frozenset[str]:
    """Extract the route paths that declare ``ExternalIoRoute`` from an APIRouter."""
    return _collect_marked_paths(router, ExternalIoRoute)


def collect_uncapped_paths(router: APIRouter) -> frozenset[str]:
    """Extract the route paths that declare ``UncappedRoute`` from an APIRouter."""
    return _collect_marked_paths(router, UncappedRoute)


class _PathSet:
    """Concrete paths and route templates matched against a request path."""

    def __init__(self, paths: Collection[str]) -> None:
        self._exact = frozenset(path for path in paths if '{' not in path)
        self._patterns = tuple(compile_path(path)[0] for path in paths if '{' in path)

    def __contains__(self, path: object) -> bool:
        return path in self._exact or (isinstance(path, str) and any(p.match(path) for p in self._patterns))


class _ConcurrencyClass:
    """Slots and wait queue of one request class, with counters since the last report."""

    def __init__(self, name: str, *, limit: int, queue_limit: int, queue_timeout: float) -> None:
        self.name = name
        self.limit = limit
        self._slots = asyncio.Semaphore(limit)
        self._queue_limit = queue_limit
        self._queue_timeout = queue_timeout
        self._in_flight = 0
        self._waiting = 0
        self._reset_counters()

    def _reset_counters(self) -> None:
        self.waited = 0
        self.refused = 0
        self.peak_in_flight = 0
        self.peak_waiting = 0
        self.max_wait = 0.0
        self.held_seconds = 0.0

    async def enter(self) -> bool:
        """Take a slot, waiting in arrival order when none is free; ``False`` means refuse."""
        # asyncio.Semaphore is FIFO and reports locked while others wait, so a newcomer never jumps the queue.
        if self._slots.locked():
            if self._waiting >= self._queue_limit:
                self.refused += 1
                return False
            self.waited += 1
            self._waiting += 1
            self.peak_waiting = max(self.peak_waiting, self._waiting)
            started = time.monotonic()
            try:
                async with asyncio.timeout(self._queue_timeout):
                    await self._slots.acquire()
            except TimeoutError:
                self.refused += 1
                return False
            finally:
                self._waiting -= 1
                self.max_wait = max(self.max_wait, time.monotonic() - started)
        else:
            await self._slots.acquire()
        self._in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self._in_flight)
        return True

    def leave(self, held_seconds: float) -> None:
        self._in_flight -= 1
        self.held_seconds += held_seconds
        self._slots.release()

    def report(self, elapsed: float) -> None:
        """Warn when requests waited or were refused since the last report, then start over."""
        if self.waited or self.refused:
            log.warning(
                'Request concurrency [{}] busy over {:.0f}s: limit={} mean_in_flight={:.1f} peak_in_flight={} '
                'waited={} max_wait_ms={:.0f} peak_waiting={} refused={}',
                self.name,
                elapsed,
                self.limit,
                self.held_seconds / elapsed,
                self.peak_in_flight,
                self.waited,
                self.max_wait * 1000,
                self.peak_waiting,
                self.refused,
            )
        self._reset_counters()


class RequestConcurrencyLimitMiddleware:
    """Cap the HTTP requests a worker runs at once, per request class.

    ``limit`` 0 passes every request straight through.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        limit: int,
        external_io_limit: int,
        queue_limit: int,
        queue_timeout: float,
        external_io_paths: Collection[str],
        uncapped_paths: Collection[str],
        websocket_limit: int = 64,
    ) -> None:
        self.app = app
        # (default, external I/O); None when the HTTP cap is off.
        self._classes: tuple[_ConcurrencyClass, _ConcurrencyClass] | None = None
        if limit > 0:
            self._classes = (
                _ConcurrencyClass('default', limit=limit, queue_limit=queue_limit, queue_timeout=queue_timeout),
                _ConcurrencyClass(
                    'external_io', limit=external_io_limit, queue_limit=queue_limit, queue_timeout=queue_timeout
                ),
            )
        self._websocket: _ConcurrencyClass | None = None
        if websocket_limit > 0:
            self._websocket = _ConcurrencyClass('websocket', limit=websocket_limit, queue_limit=0, queue_timeout=0)
        self._external_io_paths = _PathSet(external_io_paths)
        self._uncapped_paths = _PathSet(uncapped_paths)
        self._last_report = time.monotonic()
        self._websocket_last_report = time.monotonic()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope['type'] not in ('http', 'websocket')
            or scope['path'] in PROBE_REQUEST_PATHS
            or scope['path'] in self._uncapped_paths
        ):
            await self.app(scope, receive, send)
            return

        if scope['type'] == 'websocket':
            websocket = self._websocket
            if websocket is None:
                await self.app(scope, receive, send)
                return
            if not await websocket.enter():
                self._maybe_report((websocket,), websocket=True)
                await self._refuse_websocket(send, scope, v1=uses_v1_contract(scope))
                return
            started = time.monotonic()
            try:
                await self.app(scope, receive, send)
            finally:
                websocket.leave(time.monotonic() - started)
                self._maybe_report((websocket,), websocket=True)
            return

        classes = self._classes
        if classes is None:
            await self.app(scope, receive, send)
            return

        default, external_io = classes
        request_class = external_io if scope['path'] in self._external_io_paths else default
        if not await request_class.enter():
            self._maybe_report(classes)
            await self._refuse(send, v1=uses_v1_contract(scope))
            return
        started = time.monotonic()
        try:
            await self.app(scope, receive, send)
        finally:
            request_class.leave(time.monotonic() - started)
            self._maybe_report(classes)

    def _maybe_report(self, classes: tuple[_ConcurrencyClass, ...], *, websocket: bool = False) -> None:
        now = time.monotonic()
        if websocket:
            elapsed = now - self._websocket_last_report
            if elapsed < _REPORT_INTERVAL_SECONDS:
                return
            self._websocket_last_report = now
        else:
            elapsed = now - self._last_report
            if elapsed < _REPORT_INTERVAL_SECONDS:
                return
            self._last_report = now
        for request_class in classes:
            request_class.report(elapsed)

    @staticmethod
    async def _refuse(send: Send, *, v1: bool = False) -> None:
        """Send the 503 refusal of a request that never reached the application.

        Executes before context initialization and locale negotiation, using default
        locale formatting and omitting trace context.
        """
        if v1:
            payload: dict[str, object] = {'error': {'code': 'unavailable', 'retryable': True}}
        else:
            payload = error_envelope(
                code=StandardResponseCode.HTTP_503,
                msg='The server is busy and did not process the request. Please try again shortly',
            )
        body = json.encode(payload)
        await send({
            'type': 'http.response.start',
            'status': StandardResponseCode.HTTP_503,
            'headers': [
                (b'content-type', b'application/json'),
                (b'content-length', str(len(body)).encode()),
                (b'cache-control', b'no-store'),
                (b'retry-after', str(_RETRY_AFTER_SECONDS).encode()),
            ],
        })
        await send({'type': 'http.response.body', 'body': body})

    @staticmethod
    async def _refuse_websocket(send: Send, scope: Scope, *, v1: bool = False) -> None:
        """Refuse a WebSocket upgrade when the request class has no free slot."""
        if v1:
            payload: dict[str, object] = {'error': {'code': 'unavailable', 'retryable': True}}
        else:
            payload = error_envelope(
                code=StandardResponseCode.HTTP_503,
                msg='The server is busy and did not process the request. Please try again shortly',
            )
        body = json.encode(payload)
        if 'websocket.http.response' in scope.get('extensions', {}):
            await send({
                'type': 'websocket.http.response.start',
                'status': StandardResponseCode.HTTP_503,
                'headers': [
                    (b'content-type', b'application/json'),
                    (b'content-length', str(len(body)).encode()),
                    (b'cache-control', b'no-store'),
                    (b'retry-after', str(_RETRY_AFTER_SECONDS).encode()),
                ],
            })
            await send({'type': 'websocket.http.response.body', 'body': body})
            return
        await send({'type': 'websocket.close', 'code': 1008})
