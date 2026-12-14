"""초기 설정 전 진입 제한.

설치가 `pending`이면 다음만 통과시킨다.

- `GET`·`HEAD` `/ready`, `/health`, `/setup`(SPA 화면), 정적 자산(`/assets/…`, 파비콘)
- `POST /api/v1/console/setup`

그 밖의 `/api/*`는 `409 SETUP_REQUIRED` 오류 본문으로, 나머지 경로는 `303 Location: /setup`으로 돌려보낸다.
`closed` 뒤에는 설정 화면과 설정 API의 하위 경로를 404로 막는다.

설치 상태를 알 수 없으면 상태 검사와 정적 자산은 통과시키고, API와 화면에는 503을 응답한다.
`closed`는 되돌릴 수 없으므로 한 번 확인하면 프로세스 안에 기억한다.
"""

import logging

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from backend.app.system.domain.installation import InstallationState
from backend.app.system.service import installation_service
from backend.common.errors import NO_STORE, error_response
from backend.core.web_screen import WEB_PATHS, web_screen

if TYPE_CHECKING:
    from starlette.applications import Starlette
    from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

SETUP_PAGE = '/setup'
SETUP_API = '/api/v1/console/setup'
_PUBLIC_READ_PATHS = frozenset({'/ready', '/health', '/favicon.ico', '/favicon.svg'})
_ASSET_PREFIX = '/assets/'
_READ_METHODS = frozenset({'GET', 'HEAD'})
_UNAVAILABLE_REASON = '서버를 일시적으로 사용할 수 없습니다. 잠시 후 다시 시도하세요.'

type StateReader = Callable[[Starlette], Awaitable[InstallationState | None]]


async def read_installation_state(app: Starlette) -> InstallationState | None:
    """앱의 DB에서 설치 상태를 읽는다. 행이 없거나 읽을 수 없으면 None이다."""
    try:
        async with app.state.db.sessions() as session:
            installation = await installation_service.read(session)
    except (SQLAlchemyError, OSError) as exc:
        log.debug('설치 상태를 읽지 못했습니다: %s', type(exc).__name__)
        return None
    return None if installation is None else installation.state


def _is_setup_page(path: str) -> bool:
    return path == SETUP_PAGE or path.startswith(SETUP_PAGE + '/')


def _public_read(method: str, path: str) -> bool:
    return method in _READ_METHODS and (path in _PUBLIC_READ_PATHS or path.startswith(_ASSET_PREFIX))


def _is_setup_request(method: str, path: str) -> bool:
    return (method in _READ_METHODS and path == SETUP_PAGE) or (method == 'POST' and path == SETUP_API)


class SetupGate:
    def __init__(self, app: ASGIApp, *, read_state: StateReader = read_installation_state) -> None:
        self.app = app
        self.read_state = read_state

    async def _installation_state(self, app: Starlette) -> InstallationState | None:
        if getattr(app.state, 'setup_closed', False):
            return InstallationState.closed
        state = await self.read_state(app)
        # DB를 기다리는 동안 다른 요청이 closed를 확인했을 수 있다.
        if state == InstallationState.closed or getattr(app.state, 'setup_closed', False):
            app.state.setup_closed = True
            return InstallationState.closed
        return state

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        method: str = scope['method']
        path: str = scope['path']
        if _public_read(method, path):
            await self.app(scope, receive, send)
            return
        state = await self._installation_state(scope['app'])
        if state == InstallationState.closed:
            if _is_setup_page(path) or path.startswith(SETUP_API + '/') or (path == SETUP_API and method != 'POST'):
                await PlainTextResponse('Not Found', status_code=404, headers=NO_STORE)(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        if state == InstallationState.pending and _is_setup_request(method, path):
            await self.app(scope, receive, send)
            return
        is_api = path == '/api' or path.startswith('/api/')
        if state is None:
            if is_api:
                response = error_response(503, 'UNAVAILABLE', _UNAVAILABLE_REASON, retryable=True)
            elif method in _READ_METHODS and path in WEB_PATHS:
                response = web_screen(status_code=503)
            else:
                response = HTMLResponse(
                    '<!doctype html><html lang="ko"><meta charset="utf-8">'
                    '<title>서비스 이용 불가</title><h1>서비스 이용 불가</h1>'
                    f'<p>{_UNAVAILABLE_REASON}</p></html>',
                    status_code=503,
                    headers=NO_STORE,
                )
        elif is_api:
            response = error_response(409, 'SETUP_REQUIRED', '초기 설정을 먼저 마쳐야 합니다.')
        else:
            response = RedirectResponse(SETUP_PAGE, status_code=303, headers=NO_STORE)
        await response(scope, receive, send)
