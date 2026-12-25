"""Stream server-sent events until the source ends or the client leaves."""

import asyncio

from typing import TYPE_CHECKING

from starlette.responses import Response

from backend.common.log import log

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from starlette.types import Receive, Scope, Send


async def _wait_for_disconnect(receive: Receive) -> None:
    while (await receive())['type'] != 'http.disconnect':
        pass


class EventStreamResponse(Response):
    """An open ``text/event-stream`` response over already encoded events.

    ``overdue`` returns when an ending source has waited long enough for a client that stopped reading. ``release``
    is called once, as soon as nothing more will be sent.
    """

    media_type = 'text/event-stream'

    def __init__(
        self,
        events: AsyncIterator[bytes],
        *,
        overdue: Callable[[], Awaitable[None]],
        release: Callable[[], None],
    ) -> None:
        # No body is set, so no Content-Length is sent for the open stream.
        self.status_code = 200
        self.background = None
        self.init_headers({'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
        self._events = events
        self._overdue = overdue
        self._release = release

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def write() -> None:
            await send({'type': 'http.response.start', 'status': self.status_code, 'headers': self.raw_headers})
            async for event in self._events:
                await send({'type': 'http.response.body', 'body': event, 'more_body': True})
            await send({'type': 'http.response.body', 'body': b'', 'more_body': False})

        tasks: list[asyncio.Task] = []
        try:
            writer = asyncio.create_task(write())
            tasks = [
                writer,
                asyncio.create_task(_wait_for_disconnect(receive)),
                asyncio.ensure_future(self._overdue()),
            ]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if writer.done() and not writer.cancelled() and (error := writer.exception()) is not None:
                log.warning('An event stream ended early ({})', type(error).__name__)
        finally:
            self._release()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
