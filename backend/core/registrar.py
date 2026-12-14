"""FastAPI 앱 조립과 시작 검사."""

import logging

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from sqlalchemy.exc import SQLAlchemyError

from backend import __version__
from backend.app.console.api.assignments import router as assignment_router
from backend.app.console.api.auth import login_router
from backend.app.console.api.auth import router as auth_router
from backend.app.console.api.invites import router as invite_router
from backend.app.console.api.invites import signup_router
from backend.app.console.api.projects import router as project_router
from backend.app.console.api.setup import router as setup_router
from backend.app.system.service import audit_service, installation_service
from backend.app.user.domain.jwt_codec import JwtCodec
from backend.app.user.security.session import has_legacy_credential
from backend.app.user.service.session_service import SessionRequiredError
from backend.common.errors import RequestError
from backend.common.rate_limit import RateLimit
from backend.core.conf import Settings, get_settings
from backend.core.health import router as health_router
from backend.core.ready import router as ready_router
from backend.core.storage import ObjectStore
from backend.database.db import Database
from backend.middleware.setup_gate import SetupGate

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from starlette.responses import JSONResponse

log = logging.getLogger(__name__)


class InstanceMismatchError(RuntimeError):
    """설정의 INSTANCE_ID가 DB에 고정된 instance_id와 다르다. 다른 스택의 DB를 가리킨 것이다."""


async def verify_instance(settings: Settings, db: Database) -> None:
    """DB에 설치 행이 있으면 instance_id가 설정과 같아야 한다. DB에 닿지 않으면 `/ready`에 맡기고 넘어간다."""
    try:
        async with db.sessions() as session:
            installation = await installation_service.read(session)
    except (SQLAlchemyError, OSError) as exc:
        log.warning('시작할 때 DB를 확인하지 못했습니다: %s', type(exc).__name__)
        return
    if installation is not None and installation.instance_id != settings.INSTANCE_ID:
        raise InstanceMismatchError('DB의 instance_id가 설정의 INSTANCE_ID와 다릅니다. 다른 스택의 DB입니다.')


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    settings: Settings = app.state.settings
    db = Database(settings)
    store = ObjectStore(settings)
    try:
        await verify_instance(settings, db)
        app.state.db = db
        app.state.store = store
        yield
    finally:
        store.close()
        await db.dispose()


async def handle_request_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestError)
    if isinstance(exc, SessionRequiredError) and has_legacy_credential(request):
        db: Database = request.app.state.db
        async with db.sessions.begin() as session:
            await audit_service.record_legacy_credential_rejected(
                session, request.client.host if request.client else ''
            )
    return exc.response()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(
        title='qarness-web',
        version=__version__,
        lifespan=lifespan,
        # 생성한 클라이언트가 각 동작을 라우트 함수 이름으로 부른다.
        generate_unique_id_function=lambda route: route.name,
    )
    config = settings or get_settings()
    app.state.settings = config
    app.state.jwt_codec = JwtCodec(config)
    app.state.setup_closed = False
    app.state.setup_rate_limit = RateLimit()
    app.state.login_rate_limit = RateLimit()
    app.state.invite_rate_limits = {'inspect_invite': RateLimit(), 'accept_invite': RateLimit()}
    app.add_exception_handler(RequestError, handle_request_error)
    app.add_middleware(SetupGate)
    app.include_router(health_router)
    app.include_router(ready_router)
    app.include_router(setup_router)
    app.include_router(login_router)
    app.include_router(auth_router)
    app.include_router(project_router)
    app.include_router(assignment_router)
    app.include_router(invite_router)
    app.include_router(signup_router)
    return app
