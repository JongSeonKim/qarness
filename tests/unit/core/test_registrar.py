from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import httpx
import pytest

from starlette.middleware.cors import CORSMiddleware
from starlette_context.middleware import RawContextMiddleware

from backend.core import registrar
from backend.database import db
from backend.middleware.access_middleware import AccessMiddleware
from backend.middleware.body_drain_middleware import RequestBodyDrainMiddleware
from backend.middleware.body_limit_middleware import RequestBodyLimitMiddleware
from backend.middleware.concurrency_limit_middleware import RequestConcurrencyLimitMiddleware

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

    from fastapi import FastAPI

pytestmark = pytest.mark.unit


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Build the production app without resetting the test runner's log handlers."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    return registrar.register_app()


def test_middleware_executes_in_gsplay_order(app: FastAPI) -> None:
    """Place CORS and draining outside the request gates, then context and access logging."""
    assert [middleware.cls for middleware in app.user_middleware] == [
        CORSMiddleware,
        RequestBodyDrainMiddleware,
        RequestConcurrencyLimitMiddleware,
        RequestBodyLimitMiddleware,
        RawContextMiddleware,
        AccessMiddleware,
    ]


async def test_lifespan_disposes_the_database_pool(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dispose of the pool when the assembled application's lifespan exits."""
    dispose = AsyncMock()
    monkeypatch.setattr(db, 'async_engine', SimpleNamespace(dispose=dispose))
    lifespan = cast('AbstractAsyncContextManager[dict[str, Any] | None]', app.router.lifespan_context(app))
    async with lifespan:
        dispose.assert_not_awaited()

    dispose.assert_awaited_once_with()


async def test_health_get_and_head_follow_the_public_contract(app: FastAPI) -> None:
    """Expose the build revision through liveness without connecting to the database."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        get = await client.get('/health')
        head = await client.head('/health')

    assert get.status_code == head.status_code == 200
    assert get.json() == {'status': 'ok', 'buildCommit': registrar.settings.BUILD_COMMIT}
    assert head.content == b''


async def test_only_public_build_files_are_served(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Serve assets and favicons without SPA fallback or files outside the build."""
    dist = tmp_path / 'dist'
    assets = dist / 'assets'
    assets.mkdir(parents=True)
    (assets / 'app.js').write_text('export {};')
    (dist / 'favicon.svg').write_text('<svg/>')
    (dist / 'index.html').write_text('<html>console</html>')
    outside_dist = tmp_path / 'outside.txt'
    outside_dist.write_text('outside the build')
    (dist / 'favicon.ico').symlink_to(outside_dist)
    (assets / outside_dist.name).symlink_to(outside_dist)

    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', dist)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        assert (await client.get('/assets/app.js')).text == 'export {};'
        assert (await client.get('/favicon.svg')).text == '<svg/>'
        head = await client.head('/favicon.svg')
        assert head.status_code == 200
        assert head.content == b''
        for path in ('/assets/missing.js', '/assets/outside.txt', '/favicon.ico', '/index.html', '/setup'):
            assert (await client.get(path)).status_code == 404


async def test_readiness_reports_unknown_installation_as_unavailable(app: FastAPI) -> None:
    """Fail closed while installation state cannot be read."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        get = await client.get('/ready')
        head = await client.head('/ready')

    assert get.status_code == head.status_code == 503
    assert get.json() == {'state': 'unavailable'}
    assert head.content == b''
    assert get.headers['cache-control'] == head.headers['cache-control'] == 'no-store'
