"""콘솔 로그인, 갱신, 로그아웃과 현재 사용자."""

from math import ceil
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Cookie, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException

from backend.app.console.schema.auth import CurrentUserView, LoginInput
from backend.app.console.schema.setup import SetupError
from backend.app.user.domain.jwt_codec import ACCESS_TTL
from backend.app.user.security.session import CurrentAccess, CurrentUser, require_origin
from backend.app.user.service import session_service
from backend.common.errors import NO_STORE, error_response
from backend.core.conf import ACCESS_COOKIE, REFRESH_COOKIE
from backend.database.db import Database

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from backend.app.user.domain.jwt_codec import JwtCodec
    from backend.common.rate_limit import RateLimit

_PREFIX = '/api/v1/console'
_AUTH_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {'model': SetupError, 'description': '인증 실패'},
    403: {'model': SetupError, 'description': '요청 출처 또는 사용자 불일치'},
}


class LoginRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            require_origin(request)
            limiter: RateLimit = request.app.state.login_rate_limit
            retry_after = limiter.admit(request.client.host if request.client else '')
            if retry_after is not None:
                response = error_response(429, 'RATE_LIMITED', '잠시 뒤 다시 시도하세요.', retryable=True)
                response.headers['Retry-After'] = str(retry_after)
                return response

            try:
                return await handler(request)
            except RequestValidationError:
                pass
            except HTTPException as exc:
                if exc.status_code != 400:
                    raise
            return error_response(422, 'INVALID_PAYLOAD', '이메일 또는 암호의 형식을 확인하세요.')

        return guarded


login_router = APIRouter(prefix=_PREFIX, tags=['콘솔 인증'], route_class=LoginRoute)
router = APIRouter(prefix=_PREFIX, tags=['콘솔 인증'])


def _session_response(request: Request, session: session_service.SessionCredentials, response: Response) -> None:
    codec: JwtCodec = request.app.state.jwt_codec
    remaining = ceil((session.expires_at - session.issued_at).total_seconds())
    response.headers.update(NO_STORE)
    response.set_cookie(
        ACCESS_COOKIE,
        codec.encode(session.claims, session.issued_at),
        max_age=min(int(ACCESS_TTL.total_seconds()), remaining),
        secure=True,
        httponly=True,
        samesite='strict',
    )
    response.set_cookie(
        REFRESH_COOKIE,
        session.refresh_secret,
        max_age=remaining,
        secure=True,
        httponly=True,
        samesite='strict',
    )


@login_router.post(
    '/login',
    response_model=CurrentUserView,
    responses={
        **_AUTH_ERRORS,
        422: {'model': SetupError, 'description': '입력 형식 오류'},
        429: {'model': SetupError, 'description': '로그인 요청률 초과'},
    },
)
async def login(request: Request, data: LoginInput, response: Response) -> CurrentUserView:
    """로그인 응답의 계정 UUID를 이후 요청의 X-QA-User에 쓴다."""
    db: Database = request.app.state.db
    session, actor = await session_service.login(db.sessions, data.email, data.password.get_secret_value())
    _session_response(request, session, response)
    return CurrentUserView(
        account_id=actor.account_id, email=actor.email, roles=sorted(actor.roles), permissions=sorted(actor.permissions)
    )


@router.post('/refresh', status_code=204, response_class=Response, responses=_AUTH_ERRORS)
async def refresh(request: Request, secret: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None) -> Response:
    require_origin(request)
    db: Database = request.app.state.db
    session = await session_service.refresh(db.sessions, secret, request.headers.getlist('X-QA-User'))
    response = Response(status_code=204)
    _session_response(request, session, response)
    return response


@router.post('/logout', status_code=204, response_class=Response, responses=_AUTH_ERRORS)
async def logout(request: Request, claims: CurrentAccess) -> Response:
    require_origin(request)
    db: Database = request.app.state.db
    await session_service.logout(db.sessions, claims, request.headers.getlist('X-QA-User'))
    response = Response(status_code=204, headers=NO_STORE)
    response.delete_cookie(ACCESS_COOKIE, secure=True, httponly=True, samesite='strict')
    response.delete_cookie(REFRESH_COOKIE, secure=True, httponly=True, samesite='strict')
    return response


@router.get('/me', responses={401: _AUTH_ERRORS[401]})
async def me(actor: CurrentUser, response: Response) -> CurrentUserView:
    response.headers.update(NO_STORE)
    return CurrentUserView(
        account_id=actor.account_id, email=actor.email, roles=sorted(actor.roles), permissions=sorted(actor.permissions)
    )
