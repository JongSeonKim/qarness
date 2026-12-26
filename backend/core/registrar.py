import asyncio

from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi_pagination import add_pagination
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, Response
from starlette_context.middleware import RawContextMiddleware
from starlette_context.plugins import RequestIdPlugin

from backend import __version__
from backend.app.console.service import environment
from backend.app.console.service.stream import ChangeStreams
from backend.app.router import include_routers
from backend.app.system.service import install_guide
from backend.common.control_connections import ControlConnections
from backend.common.exception.exception_handler import register_exception
from backend.common.lifespan import lifespan_manager
from backend.common.log import set_custom_logfile, setup_logging
from backend.common.recent_requests import RecentRequests
from backend.common.shutdown import on_exit_signal
from backend.core import entry_gate, storage, sut_secrets, system_checks
from backend.core import install_guide as guide_assets
from backend.core.audit_cursor import AuditCursorSettings
from backend.core.conf import settings
from backend.core.console_assets import ConsoleAssets
from backend.core.evidence_uploads import EvidenceUploads
from backend.core.health import router as health_router
from backend.core.path_conf import FRONTEND_DIST_DIR, PROJECT_ROOT
from backend.core.system_checks import SystemContext
from backend.middleware.access_middleware import AccessMiddleware
from backend.middleware.body_drain_middleware import RequestBodyDrainMiddleware
from backend.middleware.body_limit_middleware import RequestBodyLimitMiddleware, collect_path_limits
from backend.middleware.concurrency_limit_middleware import (
    RequestConcurrencyLimitMiddleware,
    collect_external_io_paths,
    collect_uncapped_paths,
)
from backend.middleware.contract_cache_middleware import V1_PREFIX, ContractCacheMiddleware
from backend.middleware.cors_middleware import EntryAwareCORSMiddleware, cors_options, select_cors_policy
from backend.middleware.entry_gate_middleware import EntryGateMiddleware
from backend.utils.openapi import ensure_unique_route_names, simplify_operation_ids
from backend.utils.serializers import MsgSpecJSONResponse

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from mypy_boto3_s3 import S3Client
    from starlette.requests import Request


@lifespan_manager.register
@asynccontextmanager
async def register_init(app: FastAPI) -> AsyncGenerator[None]:
    """Run controller probes during the application lifespan and close the database pool at shutdown."""
    from backend.database.db import async_db_session, async_engine

    app.state.evidence_uploads.reset()
    streams: ChangeStreams = app.state.change_streams
    task = asyncio.create_task(app.state.run_system_checks())
    purge_task = asyncio.create_task(streams.purge_periodically())
    view_task = asyncio.create_task(
        environment.watch_views(async_db_session, review_dispatch_enabled=app.state.review_dispatch_enabled)
    )
    audit_file = settings.INSTALL_GUIDE_AUDIT_FILE
    audit_task = (
        None
        if audit_file is None
        else asyncio.create_task(
            guide_assets.sync_deployments(
                async_db_session,
                audit_file,
                app.state.install_guide,
                instance_id=settings.INSTANCE_ID,
                operator=settings.INSTALL_GUIDE_OPERATOR,
                request_id=settings.INSTALL_GUIDE_CHANGE_ID,
            )
        )
    )
    try:
        # The server waits for open responses before it ends the lifespan, so the signal has to close the streams.
        with on_exit_signal(streams.shut_down):
            yield
    finally:
        await streams.aclose()
        for worker in (purge_task, view_task, audit_task, task):
            if worker is not None:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
        if app.state.evidence_client is not None:
            app.state.evidence_client.close()
        if (
            app.state.evidence_upload_client is not None
            and app.state.evidence_upload_client is not app.state.evidence_client
        ):
            app.state.evidence_upload_client.close()
        await async_engine.dispose()


def register_app(
    *,
    evidence_client: S3Client | None = None,
    upload_client: S3Client | None = None,
    uploads: EvidenceUploads | None = None,
) -> FastAPI:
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

    # Register routes before middleware collects their request body limits.
    register_logger()
    if evidence_client is None:
        try:
            evidence_client = storage.create_evidence_client(settings)
        except Exception:
            # Keep public liveness and help available when the storage adapter cannot initialize.
            evidence_client = None
    configure_app_state(app, evidence_client=evidence_client, upload_client=upload_client, uploads=uploads)
    register_router(app)
    register_middleware(app)
    register_page(app)
    register_exception(app)

    return app


def configure_app_state(
    app: FastAPI,
    *,
    evidence_client: S3Client | None,
    upload_client: S3Client | None = None,
    uploads: EvidenceUploads | None = None,
) -> None:
    """Bind application services and state to the current configuration."""
    from backend.database.db import async_db_session

    check_storage = storage.EvidenceStorageCheck(evidence_client, settings.S3_BUCKET, settings.INSTANCE_ID)
    # Readiness and system checks read the bucket every time. The entry gate reuses a recent success.
    check_storage_now = partial(check_storage, fresh=True)
    app.state.resolve_sut_secret = partial(
        sut_secrets.resolve, settings.SUT_SECRET_DIRECTORY, settings.SUT_SECRET_VERSIONS, settings.INSTANCE_ID
    )
    app.state.install_guide = install_guide.parse_install_guide(settings.INSTALL_GUIDE_URL)
    app.state.evidence_client = evidence_client
    if upload_client is None:
        try:
            upload_client = storage.create_upload_client(settings)
        except Exception:
            upload_client = None
    app.state.evidence_upload_client = upload_client
    app.state.evidence_bucket = settings.S3_BUCKET
    # Keep a second verified original available even while one reader is slow.
    app.state.evidence_download_slots = asyncio.Semaphore(2)
    store = uploads if uploads is not None else EvidenceUploads.for_settings(settings)
    store.reset()
    app.state.evidence_uploads = store
    app.state.read_entry_state = partial(entry_gate.read_entry_state, check_storage=check_storage)
    app.state.read_readiness = partial(entry_gate.read_entry_state, check_storage=check_storage_now)
    checks = system_checks.SystemChecks()
    signing_key = settings.JWT_SIGNING_KEY
    app.state.audit_cursor_settings = AuditCursorSettings(
        settings.INSTANCE_ID, signing_key.get_secret_value().encode() if signing_key is not None else None
    )
    app.state.system_context = SystemContext(checks, settings.DEPLOYMENT_CHANNEL)
    app.state.daemon_recent_requests = RecentRequests()
    app.state.control_connections = ControlConnections()
    app.state.change_streams = ChangeStreams(async_db_session)
    app.state.review_dispatch_enabled = settings.REVIEW_DISPATCH_ENABLED
    app.state.person_tc_limit = settings.PERSON_TC_LIMIT
    app.state.client_ip_header = settings.CLIENT_IP_HEADER
    app.state.run_system_checks = partial(
        system_checks.run_checks,
        checks,
        check_storage=check_storage_now,
        check_usage=partial(system_checks.check_evidence_usage, async_db_session),
        check_database=partial(system_checks.check_database, async_db_session),
        now=partial(datetime.now, UTC),
    )
    app.state.contract_prefixes = (settings.console_api_path, f'{settings.FASTAPI_API_V1_PATH}/author', V1_PREFIX)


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
    # Install inside the entry gate so setup errors precede request-size checks.
    app.add_middleware(ContractCacheMiddleware, prefixes=app.state.contract_prefixes)
    app.add_middleware(
        RequestBodyLimitMiddleware,
        path_limits=collect_path_limits(app.router),
        contract_prefixes=app.state.contract_prefixes,
    )

    # Resolve the current service from app state instead of retaining its initial binding.
    async def read_entry_state() -> str:
        return await app.state.read_entry_state()

    dist = console_dist()
    app.add_middleware(
        EntryGateMiddleware,
        read_state=read_entry_state,
        admin_page=read_page(dist, 'admin-required.html')
        or ('<h1>관리자 계정이 없습니다</h1><a href="/settings/help#first-admin">첫 관리자 도움말</a>'),
        unavailable_page=read_page(dist, 'unavailable.html') or '<h1>서버 상태를 확인할 수 없습니다</h1>',
        help_page=guide_assets.render_help(read_page(dist, 'help.html'), app.state.install_guide),
    )

    external_io_paths = collect_external_io_paths(app.router)
    app.add_middleware(
        RequestConcurrencyLimitMiddleware,
        limit=settings.REQUEST_CONCURRENCY_LIMIT,
        external_io_limit=settings.REQUEST_CONCURRENCY_IO_LIMIT,
        websocket_limit=settings.REQUEST_CONCURRENCY_WEBSOCKET_LIMIT,
        queue_limit=settings.REQUEST_CONCURRENCY_QUEUE_LIMIT,
        queue_timeout=settings.REQUEST_CONCURRENCY_QUEUE_TIMEOUT_SECONDS,
        external_io_paths=external_io_paths,
        uncapped_paths=collect_uncapped_paths(app.router),
    )
    app.add_middleware(AccessMiddleware, external_io_paths=external_io_paths)
    app.add_middleware(RawContextMiddleware, plugins=[RequestIdPlugin(force_new_uuid=True)])

    # Drain unread bodies on gate, concurrency, and application refusals.
    app.add_middleware(RequestBodyDrainMiddleware)
    if settings.MIDDLEWARE_CORS:
        app.add_middleware(EntryAwareCORSMiddleware, **cors_options(select_cors_policy()))


def register_router(app: FastAPI) -> None:
    """
    Register routes

    :param app: FastAPI application instance
    :return:
    """
    app.include_router(health_router)

    # API
    include_routers(app)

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
        app.mount('/assets', ConsoleAssets(directory=assets), name='assets')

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

    def missing_v1_route(_request: Request) -> Response:
        raise HTTPException(status_code=404)

    methods = ['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']
    app.add_route('/v1', missing_v1_route, methods=methods, include_in_schema=False, name='missing_v1_root')
    app.add_route(
        '/v1/{path:path}',
        missing_v1_route,
        methods=methods,
        include_in_schema=False,
        name='missing_v1_path',
    )

    def navigate(request: Request) -> Response:
        path = request.path_params['path']
        if path in ('api', 'assets') or path.startswith(('api/', 'assets/')) or Path(path).suffix:
            return Response(status_code=404)
        headers = {'Cache-Control': 'no-store'}
        if path == 'daemon/connect':
            headers['Content-Security-Policy'] = "form-action 'self' http://127.0.0.1:*"
        return FileResponse(index, headers=headers)

    app.add_route('/{path:path}', navigate, methods=['GET', 'HEAD'], name='console_navigation')


def register_page(app: FastAPI) -> None:
    """
    Register pagination query function

    :param app: FastAPI application instance
    :return:
    """
    add_pagination(app)
