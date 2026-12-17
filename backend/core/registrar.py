from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi_pagination import add_pagination
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import FileResponse, Response
from starlette.staticfiles import StaticFiles
from starlette_context.middleware import RawContextMiddleware
from starlette_context.plugins import RequestIdPlugin

from backend import __version__
from backend.app.router import include_routers
from backend.common.exception.exception_handler import register_exception
from backend.common.lifespan import lifespan_manager
from backend.common.log import set_custom_logfile, setup_logging
from backend.common.response.response_schema import RequestValidationErrorResponse
from backend.core import installation
from backend.core.conf import settings
from backend.core.health import router as health_router
from backend.core.path_conf import FRONTEND_DIST_DIR, PROJECT_ROOT
from backend.middleware.access_middleware import AccessMiddleware
from backend.middleware.body_drain_middleware import RequestBodyDrainMiddleware
from backend.middleware.body_limit_middleware import RequestBodyLimitMiddleware, collect_path_limits
from backend.middleware.concurrency_limit_middleware import (
    RequestConcurrencyLimitMiddleware,
    collect_external_io_paths,
    collect_uncapped_paths,
)
from backend.middleware.cors_middleware import cors_options, select_cors_policy
from backend.middleware.entry_gate_middleware import EntryGateMiddleware
from backend.utils.openapi import ensure_unique_route_names, simplify_operation_ids
from backend.utils.serializers import MsgSpecJSONResponse

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from starlette.requests import Request


@lifespan_manager.register
@asynccontextmanager
async def register_init(app: FastAPI) -> AsyncGenerator[None]:
    """Dispose of the controller's database pool at shutdown."""
    from backend.database.db import async_engine

    try:
        yield
    finally:
        await async_engine.dispose()


def register_app() -> FastAPI:
    """Register FastAPI application"""

    app = FastAPI(
        title=settings.FASTAPI_TITLE,
        version=__version__,
        description=settings.FASTAPI_DESCRIPTION,
        docs_url=settings.FASTAPI_DOCS_URL,
        redoc_url=settings.FASTAPI_REDOC_URL,
        openapi_url=settings.FASTAPI_OPENAPI_URL,
        default_response_class=MsgSpecJSONResponse,
        lifespan=lifespan_manager.build(),  # ty: ignore[invalid-argument-type]
    )

    # Register components. Routes come before middleware, which reads their request body limits.
    register_logger()
    register_router(app)
    register_middleware(app)
    register_page(app)
    register_exception(app)

    return app


def register_logger() -> None:
    """Register logger"""
    setup_logging()
    set_custom_logfile()


def register_middleware(app: FastAPI) -> None:
    """
    Register middleware (execution order from bottom to top)

    :param app: FastAPI application instance
    :return:
    """
    # Access log
    app.add_middleware(AccessMiddleware, external_io_paths=collect_external_io_paths(app.router))

    # ContextVar. Every request gets a trace id issued here; a client's X-Request-ID is never used or validated.
    app.add_middleware(RawContextMiddleware, plugins=[RequestIdPlugin(force_new_uuid=True)])

    # Request body gate. Enforced before parsing while allowing CORS headers on 413 responses.
    app.add_middleware(RequestBodyLimitMiddleware, path_limits=collect_path_limits(app.router))

    # Request concurrency cap. Inside CORS so preflights skip it and its 503 carries CORS headers; outside
    # the request handlers so their work runs within the cap.
    app.add_middleware(
        RequestConcurrencyLimitMiddleware,
        limit=settings.REQUEST_CONCURRENCY_LIMIT,
        external_io_limit=settings.REQUEST_CONCURRENCY_IO_LIMIT,
        queue_limit=settings.REQUEST_CONCURRENCY_QUEUE_LIMIT,
        queue_timeout=settings.REQUEST_CONCURRENCY_QUEUE_TIMEOUT_SECONDS,
        external_io_paths=collect_external_io_paths(app.router),
        uncapped_paths=collect_uncapped_paths(app.router),
    )

    if settings.MIDDLEWARE_CORS:
        app.add_middleware(CORSMiddleware, **cors_options(select_cors_policy()))

    dist = console_dist()
    app.add_middleware(
        EntryGateMiddleware,
        read_state=installation.read_entry_state,
        admin_page=read_page(dist, 'admin-required.html')
        or ('<h1>관리자 계정이 없습니다</h1><a href="/settings/help#first-admin">첫 관리자 도움말</a>'),
        unavailable_page=read_page(dist, 'unavailable.html') or '<h1>서버 상태를 확인할 수 없습니다</h1>',
        help_page=read_page(dist, 'help.html'),
    )

    # Drain bodies on both entry-gate and application refusals before starting the response.
    app.add_middleware(RequestBodyDrainMiddleware)


def register_router(app: FastAPI) -> None:
    """
    Register routes

    :param app: FastAPI application instance
    :return:
    """
    app.include_router(health_router)

    # API
    include_routers(
        app,
        responses={422: {'model': RequestValidationErrorResponse, 'description': '요청 검증 실패'}},
    )

    register_static(app)
    register_console_navigation(app)

    # Extra
    ensure_unique_route_names(app)
    simplify_operation_ids(app)


def console_dist() -> Path:
    return (PROJECT_ROOT / (settings.FRONTEND_DIST_DIR or FRONTEND_DIST_DIR)).resolve()


def read_page(dist: Path, name: str) -> str | None:
    path = (dist / name).resolve()
    return path.read_text(encoding='utf-8') if path.is_relative_to(dist) and path.is_file() else None


def register_static(app: FastAPI) -> None:
    """Register the console build's public assets and favicons."""
    dist = console_dist()
    if (assets := dist / 'assets').is_dir() and assets.resolve().is_relative_to(dist):
        app.mount('/assets', StaticFiles(directory=assets), name='assets')

    def favicon(request: Request) -> FileResponse:
        path = (dist / request.url.path.rsplit('/', 1)[-1]).resolve()
        if not path.is_relative_to(dist) or not path.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(path)

    for name in ('favicon.ico', 'favicon.svg'):
        app.add_route(f'/{name}', favicon, methods=['GET', 'HEAD'], name=name)


def register_console_navigation(app: FastAPI) -> None:
    dist = console_dist()
    index = (dist / 'index.html').resolve()
    if not index.is_relative_to(dist) or not index.is_file():
        return

    def navigate(request: Request) -> Response:
        path = request.path_params['path']
        if path in ('api', 'assets') or path.startswith(('api/', 'assets/')) or Path(path).suffix:
            return Response(status_code=404)
        return FileResponse(index, headers={'Cache-Control': 'no-store'})

    app.add_route('/{path:path}', navigate, methods=['GET', 'HEAD'], name='console_navigation')


def register_page(app: FastAPI) -> None:
    """
    Register pagination query function

    :param app: FastAPI application instance
    :return:
    """
    add_pagination(app)
