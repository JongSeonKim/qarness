"""초기 설정 전 진입 제한.

설치가 `closed`가 아니면 다음만 통과시킨다.

- `GET`·`HEAD` `/ready`, `/health`, `/setup`(SPA 화면), 정적 자산(`/assets/…`, 파비콘)
- `POST /api/v1/console/setup`

그 밖의 `/api/*`는 `409 SETUP_REQUIRED` 오류 본문으로, 나머지 경로는 `303 Location: /setup`으로 돌려보낸다.
`closed` 뒤에는 `/setup`과 그 하위 경로를 404로 막는다.

`closed`는 되돌릴 수 없으므로 한 번 확인하면 프로세스 안에 기억한다. 그 전에는 요청마다 DB를 읽는다. DB를 읽을 수
없으면 설정 전으로 보고 막는다.
"""

import logging

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import PlainTextResponse, RedirectResponse

from backend.app.system.domain.installation import InstallationState
from backend.app.system.service import installation_service
from backend.common.errors import NO_STORE, error_response

if TYPE_CHECKING:
    from starlette.applications import Starlette
    from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger(__name__)

SETUP_PAGE = '/setup'
SETUP_API = '/api/v1/console/setup'
_READ_PATHS = frozenset({'/ready', '/health', SETUP_PAGE, '/favicon.ico', '/favicon.svg'})
_ASSET_PREFIX = '/assets/'
_READ_METHODS = frozenset({'GET', 'HEAD'})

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


def _allowed_before_setup(method: str, path: str) -> bool:
    if method == 'POST':
        return path == SETUP_API
    return method in _READ_METHODS and (path in _READ_PATHS or path.startswith(_ASSET_PREFIX))


class SetupGate:
    def __init__(self, app: ASGIApp, *, read_state: StateReader = read_installation_state) -> None:
        self.app = app
        self.read_state = read_state

    async def _closed(self, app: Starlette) -> bool:
        if getattr(app.state, 'setup_closed', False):
            return True
        if await self.read_state(app) == InstallationState.closed:
            app.state.setup_closed = True
            return True
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        method: str = scope['method']
        path: str = scope['path']
        if await self._closed(scope['app']):
            if _is_setup_page(path):
                await PlainTextResponse('Not Found', status_code=404, headers=NO_STORE)(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        if _allowed_before_setup(method, path):
            await self.app(scope, receive, send)
            return
        if path == '/api' or path.startswith('/api/'):
            response = error_response(409, 'SETUP_REQUIRED', '초기 설정을 먼저 마쳐야 합니다.')
        else:
            response = RedirectResponse(SETUP_PAGE, status_code=303, headers=NO_STORE)
        await response(scope, receive, send)
