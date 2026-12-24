"""ASGI middleware enforcing request body size limits before body parsing.

FastAPI parses multipart request bodies prior to executing route dependencies.
This middleware intercepts incoming HTTP chunks to reject oversized payloads
early, handling both streaming/chunked requests and requests with declared
``Content-Length`` headers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import params
from fastapi.routing import iter_route_contexts
from msgspec import json
from starlette.routing import compile_path

from backend.common.daemon_contract import plain_error_body
from backend.common.response.contract_error import ContractError
from backend.common.response.response_code import StandardResponseCode
from backend.common.response.response_schema import error_envelope
from backend.middleware.contract_cache_middleware import uses_console_contract, uses_v1_contract

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastapi import APIRouter
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RequestBodyLimit:
    """Route dependency marker declaring request body size limit for the endpoint.

    Inspected at startup by ``collect_path_limits`` to configure path-based
    enforcement in ``RequestBodyLimitMiddleware``. No-op during request execution.
    """

    def __init__(self, max_bytes: int) -> None:
        if max_bytes <= 0:
            raise ValueError('A request body limit must be positive')
        self.max_bytes = max_bytes

    async def __call__(self) -> None:
        # A coroutine so FastAPI does not hop to the threadpool for a no-op.
        return None


def collect_path_limits(router: APIRouter) -> dict[str, int]:
    """Extract configured request body byte limits by route path from an APIRouter."""
    limits: dict[str, int] = {}
    for context in iter_route_contexts(router.routes):
        if context.path is None:
            continue
        for dependency in getattr(context, 'dependencies', ()):
            if isinstance(dependency, params.Depends) and isinstance(dependency.dependency, RequestBodyLimit):
                limits[context.path] = dependency.dependency.max_bytes
    return limits


class _RequestBodyTooLargeError(Exception):
    """Internal exception raised when received request body exceeds configured limit."""


class RequestBodyLimitMiddleware:
    """Enforce request body byte limits for configured route paths before parsing."""

    def __init__(
        self, app: ASGIApp, *, path_limits: Mapping[str, int], contract_prefixes: tuple[str, ...] = ()
    ) -> None:
        self.app = app
        self.path_limits = dict(path_limits)
        self.contract_prefixes = contract_prefixes
        self._dynamic_path_limits = tuple(
            (compile_path(path)[0], limit) for path, limit in self.path_limits.items() if '{' in path
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # ruff:ignore[complex-structure]
        if scope['type'] == 'websocket':
            limit = self._path_limit(scope.get('path', ''))
            if limit is not None:
                await self._limit_websocket(scope, receive, send, limit)
                return
            await self.app(scope, receive, send)
            return
        limit = self._path_limit(scope.get('path', '')) if scope['type'] == 'http' else None
        if limit is None:
            await self.app(scope, receive, send)
            return

        declared = self._declared_body_length(scope)
        if declared is not None and declared > limit:
            await self._refuse(scope, send)
            return

        received = 0
        overflowed = False
        response_started = False

        async def limited_receive() -> Message:
            nonlocal overflowed, received
            message = await receive()
            if message['type'] == 'http.request':
                received += len(message.get('body', b''))
                if received > limit:
                    overflowed = True
                    raise _RequestBodyTooLargeError
            return message

        async def counting_send(message: Message) -> None:
            nonlocal response_started
            # FastAPI converts exceptions raised while reading the body into a
            # 400 response. Hold that response back after an overflow so the
            # middleware can emit its stable 413 envelope once the app returns.
            if overflowed and not response_started:
                return
            if message['type'] == 'http.response.start':
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, counting_send)
        except _RequestBodyTooLargeError:
            if response_started:
                # The downstream application responded prematurely; avoid corrupting ASGI stream.
                raise
            await self._refuse(scope, send)
            return
        if overflowed and not response_started:
            await self._refuse(scope, send)

    async def _limit_websocket(self, scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        """Close a WebSocket carrying a frame larger than the route's byte limit."""

        async def limited_receive() -> Message:
            message = await receive()
            if message['type'] == 'websocket.receive':
                payload = message.get('bytes') or b''
                text = message.get('text')
                size = max(len(payload), len(text.encode('utf-8')) if text is not None else 0)
                if size > limit:
                    await send({'type': 'websocket.close', 'code': 1009})
                    return {'type': 'websocket.disconnect', 'code': 1009}
            return message

        await self.app(scope, limited_receive, send)

    def _path_limit(self, path: str) -> int | None:
        """Resolve a configured limit for a concrete path or route template."""
        exact = self.path_limits.get(path)
        if exact is not None:
            return exact
        for pattern, limit in self._dynamic_path_limits:
            if pattern.match(path):
                return limit
        return None

    @staticmethod
    def _declared_body_length(scope: Scope) -> int | None:
        """Extract integer value from ``Content-Length`` header if present and valid."""
        for name, value in scope.get('headers', ()):
            if name == b'content-length':
                try:
                    return int(value)
                except ValueError:
                    return None
        return None

    async def _refuse(self, scope: Scope, send: Send) -> None:
        """Send 413 Payload Too Large response envelope.

        Executes before route matching, context initialization, and locale negotiation,
        using default locale formatting and omitting trace context.
        """
        if uses_v1_contract(scope):
            body = json.encode(plain_error_body('invalid_request', retryable=False))
            headers = [
                (b'content-type', b'application/json'),
                (b'content-length', str(len(body)).encode()),
                (b'cache-control', b'no-store'),
            ]
            await send({
                'type': 'http.response.start',
                'status': StandardResponseCode.HTTP_413,
                'headers': headers,
            })
            await send({'type': 'http.response.body', 'body': body})
            return
        contract = uses_console_contract(scope, self.contract_prefixes)
        if contract:
            payload = ContractError(
                code='PAYLOAD_TOO_LARGE', reason='Request body is too large', retryable=False
            ).model_dump()
        else:
            payload = error_envelope(
                code=StandardResponseCode.HTTP_413,
                msg='Request body is too large. Please reduce the file size and try again',
            )
        body = json.encode(payload)
        headers = [(b'content-type', b'application/json'), (b'content-length', str(len(body)).encode())]
        if contract:
            headers.append((b'cache-control', b'no-store'))
        await send({
            'type': 'http.response.start',
            'status': StandardResponseCode.HTTP_413,
            'headers': headers,
        })
        await send({'type': 'http.response.body', 'body': body})
