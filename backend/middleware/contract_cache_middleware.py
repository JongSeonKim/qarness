from typing import TYPE_CHECKING

from starlette.datastructures import MutableHeaders

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


def uses_console_contract(scope: Scope, prefixes: tuple[str, ...]) -> bool:
    path = scope.get('path', '')
    return any(path == prefix or path.startswith(prefix + '/') for prefix in prefixes)


class ContractCacheMiddleware:
    """Prevent caching handled console and author responses."""

    def __init__(self, app: ASGIApp, *, prefixes: tuple[str, ...]) -> None:
        self.app = app
        self.prefixes = prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http' or not uses_console_contract(scope, self.prefixes):
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message['type'] == 'http.response.start' and 'route' in scope and message['status'] != 405:
                MutableHeaders(scope=message)['Cache-Control'] = 'no-store'
            await send(message)

        await self.app(scope, receive, send_no_store)
