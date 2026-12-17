from time import perf_counter
from typing import TYPE_CHECKING

from starlette.routing import compile_path

from backend.common.log import log
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


class AccessMiddleware:
    """Access Log Middleware"""

    def __init__(self, app: ASGIApp, *, external_io_paths: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.external_io_patterns = tuple(compile_path(path)[0] for path in external_io_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """
        Log request starts and completion of external I/O requests.

        :param scope: ASGI connection scope
        :param receive: ASGI receive channel
        :param send: ASGI send channel
        :return:
        """
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        path: str = scope['path']

        if scope['method'] != 'OPTIONS':
            # Query strings carry user input, so only the path is logged.
            log.debug('--> Request start [{}]', path)

        external_io = any(pattern.fullmatch(path.rstrip('/')) for pattern in self.external_io_patterns)
        status_code: int | None = None

        async def send_with_status(message: Message) -> None:
            nonlocal status_code
            if message['type'] == 'http.response.start':
                status_code = message['status']
            await send(message)

        started = perf_counter()
        try:
            await self.app(scope, receive, send_with_status)
        finally:
            if external_io or status_code in (409, 503):
                log.info(
                    '<-- Request complete [{} {}] status={} elapsed_seconds={:.3f} trace_id={}',
                    scope['method'],
                    path,
                    status_code or 500,
                    perf_counter() - started,
                    get_request_trace_id(),
                )
        if external_io:
            log.debug('<-- Request complete [{}] status={}', path, status_code)
