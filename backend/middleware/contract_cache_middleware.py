from typing import TYPE_CHECKING

from starlette.datastructures import MutableHeaders

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


V1_PREFIX = '/v1'


def is_v1_path(path: str) -> bool:
    return path == V1_PREFIX or path.startswith(V1_PREFIX + '/')


def uses_v1_contract(scope: Scope) -> bool:
    return is_v1_path(scope.get('path', ''))


def uses_console_contract(scope: Scope, prefixes: tuple[str, ...]) -> bool:
    path = scope.get('path', '')
    return any(path == prefix or path.startswith(prefix + '/') for prefix in prefixes)


class ContractCacheMiddleware:
    """Prevent caching handled console, author and PC control responses."""

    def __init__(self, app: ASGIApp, *, prefixes: tuple[str, ...]) -> None:
        self.app = app
        self.prefixes = prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http' or not uses_console_contract(scope, self.prefixes):
            await self.app(scope, receive, send)
            return
        is_v1 = uses_v1_contract(scope)

        async def send_no_store(message: Message) -> None:
            if message['type'] == 'http.response.start' and (is_v1 or ('route' in scope and message['status'] != 405)):
                headers = MutableHeaders(scope=message)
                headers.setdefault('Cache-Control', 'no-store')
            await send(message)

        await self.app(scope, receive, send_no_store)
