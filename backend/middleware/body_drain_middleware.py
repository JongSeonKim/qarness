"""Consume unread HTTP bodies before starting a response, within bounded work."""

import asyncio

from typing import TYPE_CHECKING

from starlette.datastructures import Headers

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RequestBodyDrainMiddleware:
    """Preserve upstream connections when the application responds before reading the body.

    The server closes a connection whose response ended with the body unread. A proxy still writing that body gets a
    write failure, answers 502 instead of the application's response, and takes the upstream out of rotation.
    ``max_bytes`` is the largest body the front proxy forwards. It exceeds every route limit, so oversized refusals
    drain too.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int = 12 * 1024 * 1024, timeout: float = 5.0) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.timeout = timeout

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if headers.get('content-length', '0') == '0' and 'transfer-encoding' not in headers:
            await self.app(scope, receive, send)
            return

        finished = False
        received = 0

        async def tracked_receive() -> Message:
            nonlocal finished, received
            message = await receive()
            # A disconnect message carries neither field, so it ends the body too.
            received += len(message.get('body', b''))
            finished = not message.get('more_body', False)
            return message

        async def drain() -> None:
            try:
                remaining = self._remaining_timeout(scope)
                async with asyncio.timeout(remaining):
                    # Count the entire body, including chunks already consumed by the app.
                    while not finished and received <= self.max_bytes and remaining > 0:
                        await tracked_receive()
            except TimeoutError:
                # A stalled sender must not indefinitely hold back the application's response.
                pass

        async def draining_send(message: Message) -> None:
            if message['type'] == 'http.response.start':
                await drain()
            await send(message)

        try:
            await self.app(scope, tracked_receive, draining_send)
        except Exception:
            # The server error handler answers outside this middleware, so its 500 never passes draining_send.
            await drain()
            raise

    def _remaining_timeout(self, scope: Scope) -> float:
        deadline = scope.get('body_drain_deadline')
        return self.timeout if deadline is None else min(self.timeout, deadline - asyncio.get_running_loop().time())
