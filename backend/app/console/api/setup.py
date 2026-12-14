"""일회성 비밀로 첫 관리자 계정을 만든다."""

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException

from backend.app.console.schema.setup import Setup, SetupError
from backend.app.system.domain.installation import InstallationState
from backend.app.system.service import audit_service, installation_service
from backend.app.user.domain import credentials
from backend.app.user.service import account_service
from backend.common.errors import NO_STORE, error_response
from backend.database.db import Database
from backend.middleware.setup_gate import SETUP_API

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from backend.app.console.api.setup_limit import SetupRateLimit
    from backend.core.conf import Settings


def _closed() -> Response:
    return error_response(409, 'SETUP_CLOSED', '초기 설정을 완료할 수 없거나 이미 마쳤습니다.')


def _invalid_payload() -> Response:
    return error_response(422, 'INVALID_PAYLOAD', '설정 비밀, 이메일 또는 암호의 형식을 확인하세요.')


class SetupRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            state = request.app.state
            if state.setup_closed:
                return _closed()

            settings: Settings = state.settings
            if request.headers.getlist('origin') != [settings.PUBLIC_ORIGIN]:
                return error_response(403, 'ORIGIN_MISMATCH', '요청 출처가 설정된 Origin과 다릅니다.')

            limiter: SetupRateLimit = state.setup_rate_limit
            retry_after = limiter.admit(request.client.host if request.client else '')
            if retry_after is not None:
                response = error_response(429, 'RATE_LIMITED', '잠시 뒤 다시 시도하세요.', retryable=True)
                response.headers['Retry-After'] = str(retry_after)
                return response

            try:
                return await handler(request)
            except RequestValidationError:
                return _invalid_payload()
            except HTTPException as exc:
                if exc.status_code == 400:
                    return _invalid_payload()
                raise

        return guarded


router = APIRouter(tags=['초기 설정'], route_class=SetupRoute)


@router.post(
    SETUP_API,
    summary='첫 관리자 생성',
    status_code=201,
    response_class=Response,
    responses={
        403: {'model': SetupError, 'description': '요청 출처 또는 설정 비밀 불일치'},
        409: {'model': SetupError, 'description': '초기 설정을 완료할 수 없거나 이미 마침'},
        422: {'model': SetupError, 'description': '입력 형식 오류'},
        429: {
            'model': SetupError,
            'description': '초기 설정 요청률 초과',
            'headers': {'Retry-After': {'schema': {'type': 'integer', 'minimum': 1}}},
        },
        503: {'model': SetupError, 'description': '설치 상태를 확인할 수 없음'},
    },
)
async def create_initial_admin(request: Request, setup: Setup) -> Response:
    """Origin과 일회성 비밀을 확인하는 공개 요청. 세션이나 X-QA-User가 필요하지 않다."""
    digest = setup.digest()
    db: Database = request.app.state.db
    async with db.sessions() as session:
        installation = await installation_service.read_setup(session)
        if installation is None or installation.state != InstallationState.pending:
            return _closed()
        if not installation.matches(digest):
            await audit_service.record(session, 'setup.rejected', details={'reason': 'INVALID_SETUP_SECRET'})
            await session.commit()
            return error_response(403, 'INVALID_SETUP_SECRET', '설정 비밀이 일치하지 않습니다.')

        # 미리 확인하는 데 쓴 읽기 트랜잭션을 끝내고 연결을 돌려준다.
        await session.rollback()
        password_hash = await run_in_threadpool(credentials.hash_password, setup.password.get_secret_value())

        async with session.begin():
            installation = await installation_service.read_setup(session, for_update=True)
            if (
                installation is None
                or installation.state != InstallationState.pending
                or not installation.matches(digest)
                or await account_service.count(session)
            ):
                return _closed()
            admin_id = await account_service.create_initial_admin(
                session, email=setup.email, password_hash=password_hash
            )
            await installation_service.complete_setup(session, admin_id=admin_id)

    request.app.state.setup_closed = True
    return Response(status_code=201, headers=NO_STORE)
