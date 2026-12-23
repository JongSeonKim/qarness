from typing import TYPE_CHECKING
from urllib.parse import unquote_to_bytes, urlencode

from msgspec import json as msgspec_json
from starlette.responses import HTMLResponse, Response
from starlette.routing import get_route_path

from backend.common.response.contract_error import ContractError
from backend.middleware.contract_cache_middleware import is_v1_path, uses_v1_contract
from backend.utils.serializers import MsgSpecJSONResponse

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.types import ASGIApp, Receive, Scope, Send

_NO_STORE = {'Cache-Control': 'no-store'}
_PUBLIC = frozenset({'/health', '/ready', '/favicon.svg', '/favicon.ico'})


def _is_api_path(path: str) -> bool:
    return path == '/api' or path.startswith('/api/')


def _plain_error(code: str, *, retryable: bool) -> dict[str, object]:
    return {'error': {'code': code, 'retryable': retryable}}


def _help_location(raw_query: bytes) -> str:
    pairs: list[tuple[bytes, bytes]] = []
    for part in raw_query.split(b'&'):
        if not part:
            continue
        name, _, value = part.partition(b'=')
        name = unquote_to_bytes(name.replace(b'+', b' '))
        if name != b'route':
            pairs.append((name, unquote_to_bytes(value.replace(b'+', b' '))))
    query = urlencode(pairs)
    return f'/settings/help?{query}' if query else '/settings/help'


class EntryGateMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        *,
        read_state: Callable[[], Awaitable[str]],
        admin_page: str,
        unavailable_page: str,
        help_page: str | None,
    ) -> None:
        self.app = app
        self.read_state = read_state
        self.admin_page = admin_page
        self.unavailable_page = unavailable_page
        self.help_page = help_page

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'websocket':
            await self._handle_websocket(scope, receive, send)
            return
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        path, method = get_route_path(scope), scope['method']
        is_read = method in ('GET', 'HEAD')
        if is_read and (path in _PUBLIC or path.startswith('/assets/')):
            await self.app(scope, receive, send)
            return

        response = self.public_help(scope, path) if is_read else None
        if response is None:
            state = await self.read_state()
            if state == 'ready':
                delegate = scope.get('entry_preflight_response', self.app)
                await delegate(scope, receive, send)
                return
            response = self.blocked_response(path, is_read=is_read, admin_required=state == 'admin_required')

        if method == 'HEAD':
            response.body = b''
        await response(scope, receive, send)

    async def _handle_websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        state = await self.read_state()
        if state == 'ready':
            delegate = scope.get('entry_preflight_response', self.app)
            await delegate(scope, receive, send)
            return
        if not uses_v1_contract(scope):
            await send({'type': 'websocket.close', 'code': 1008})
            return
        body = msgspec_json.encode(_plain_error('unavailable', retryable=True))
        headers = [
            (b'content-type', b'application/json'),
            (b'content-length', str(len(body)).encode()),
            (b'cache-control', b'no-store'),
        ]
        if 'websocket.http.response' in scope.get('extensions', {}):
            await send({'type': 'websocket.http.response.start', 'status': 503, 'headers': headers})
            await send({'type': 'websocket.http.response.body', 'body': body})
            return
        await send({'type': 'websocket.close', 'code': 1008})

    def public_help(self, scope: Scope, path: str) -> Response | None:
        if path == '/settings/help':
            if self.help_page is None:
                return Response(status_code=404, headers=_NO_STORE)
            return HTMLResponse(self.help_page, headers=_NO_STORE)
        if path == '/help':
            location = _help_location(scope['query_string'])
            return Response(status_code=308, headers={**_NO_STORE, 'Location': location})
        return None

    def blocked_response(self, path: str, *, is_read: bool, admin_required: bool) -> Response:
        if is_v1_path(path):
            return MsgSpecJSONResponse(_plain_error('unavailable', retryable=True), status_code=503, headers=_NO_STORE)
        status = 409 if admin_required else 503
        if _is_api_path(path):
            error = ContractError(
                code='ADMIN_REQUIRED' if admin_required else 'UNAVAILABLE',
                reason='관리자 계정이 없습니다.' if admin_required else '서버 상태를 확인할 수 없습니다.',
                retryable=not admin_required,
            )
            return MsgSpecJSONResponse(error.model_dump(), status_code=status, headers=_NO_STORE)
        if is_read:
            page = self.admin_page if admin_required else self.unavailable_page
            return HTMLResponse(page, status_code=200 if admin_required else 503, headers=_NO_STORE)
        return Response(status_code=404 if admin_required else 503, headers=_NO_STORE)
