from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

pytestmark = pytest.mark.api


@pytest.mark.parametrize('origin', ['https://web.example', 'https://untrusted.example'])
async def test_cors_uses_one_policy_for_success_preflight_and_500(
    fresh_http_app: Callable[[], FastAPI], origin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply the configured allowlist even when Starlette answers outside the CORS middleware."""
    allowed_origin = 'https://web.example'
    monkeypatch.setattr(registrar.settings, 'CORS_ALLOWED_ORIGINS', [allowed_origin])
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))

    def include_fixture_route(app: FastAPI) -> None:
        @app.get('/test/error')
        def error() -> None:
            raise RuntimeError('unexpected failure')

        @app.get('/v1/test/error')
        def daemon_error() -> None:
            raise RuntimeError('unexpected failure')

        @app.get('/v1/test/assertion')
        def daemon_assertion() -> None:
            raise AssertionError('unexpected failure')

    monkeypatch.setattr(registrar, 'include_routers', include_fixture_route)
    app = fresh_http_app()

    headers = {'Origin': origin}
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url='https://api.example') as client:
        health = await client.get('/health', headers=headers)
        preflight = await client.options(
            '/health',
            headers={**headers, 'Access-Control-Request-Method': 'GET'},
        )
        failure = await client.get('/test/error', headers=headers)
        daemon_failures = [await client.get(path, headers=headers) for path in ('/v1/test/error', '/v1/test/assertion')]

    expected_origin = origin if origin == allowed_origin else None
    assert health.status_code == 200
    assert failure.status_code == 500
    assert failure.json()['code'] == 500
    for response in daemon_failures:
        assert response.status_code == 500
        assert response.json() == {'error': {'code': 'internal', 'retryable': True}}
        assert response.headers['cache-control'] == 'no-store'
    assert preflight.status_code == (200 if expected_origin else 400)
    for response in (health, failure, preflight, *daemon_failures):
        assert response.headers.get('access-control-allow-origin') == expected_origin
        if expected_origin:
            assert 'Origin' in response.headers['vary']
            assert response.headers['access-control-allow-credentials'] == 'true'


async def test_route_body_limit_refusal_carries_cors(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi import APIRouter, Depends

    from backend.middleware.body_limit_middleware import RequestBodyLimit

    origin = 'https://web.example'
    monkeypatch.setattr(registrar.settings, 'CORS_ALLOWED_ORIGINS', [origin])
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    router = APIRouter()

    @router.post('/items', dependencies=[Depends(RequestBodyLimit(1))])
    def upload() -> None:
        pytest.fail('oversized request reached the route')

    def include_routers(app: FastAPI) -> None:
        app.include_router(router, prefix='/api/v1/example')

    monkeypatch.setattr(registrar, 'include_routers', include_routers)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=fresh_http_app()), base_url='https://api.example'
    ) as client:
        response = await client.post('/api/v1/example/items', headers={'Origin': origin}, content=b'12')

    assert response.status_code == 413
    assert response.json()['code'] == 413
    assert response.headers['access-control-allow-origin'] == origin
