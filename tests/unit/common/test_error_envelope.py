"""Exercise GSPlay's exception registrations through the qarness-web registrar."""

from typing import TYPE_CHECKING

import httpx
import pytest

from fastapi import FastAPI, HTTPException

from backend.common.exception.errors import CustomError
from backend.common.response.response_code import CustomCodeBase
from backend.core import registrar

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

    from backend.common.response.openapi import OpenAPIResponses

pytestmark = pytest.mark.unit

_PREFIX = '/api/v1/example'


class _ExampleError(CustomCodeBase):
    blocked = (40302, 'Blocked')


class _RefuseBeforeRouting:
    """Raise a typed failure outside the routed exception handlers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'http' and scope['path'] == f'{_PREFIX}/blocked':
            raise CustomError(error=_ExampleError.blocked, http_status=403)
        await self.app(scope, receive, send)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Register synthetic operations for each handler exercised by the source suite."""

    def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
        @app.get(f'{_PREFIX}/unauthorized')
        def unauthorized() -> None:
            raise HTTPException(401, detail='credential detail', headers={'WWW-Authenticate': 'Bearer'})

        @app.get(f'{_PREFIX}/validated', responses=responses)
        def validated(count: int) -> int:
            return count

        @app.get(f'{_PREFIX}/asserted')
        def asserted() -> None:
            raise AssertionError('invariant detail')

        @app.get(f'{_PREFIX}/crashed')
        def crashed() -> None:
            raise RuntimeError('internal detail')

    monkeypatch.setattr(registrar, 'include_routers', include_routers)
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    instance = registrar.register_app()
    instance.add_middleware(_RefuseBeforeRouting)
    return instance


@pytest.mark.parametrize(
    ('path', 'status', 'code', 'blocked_detail'),
    [
        ('/unauthorized', 401, 401, 'credential detail'),
        ('/validated?count=invalid-value', 422, 422, 'invalid-value'),
        ('/asserted', 500, 500, 'invariant detail'),
        ('/crashed', 500, 500, 'internal detail'),
        ('/blocked', 403, _ExampleError.blocked.code, 'internal detail'),
    ],
)
async def test_registered_handlers_mask_details_and_keep_status_and_code(
    app: FastAPI, path: str, status: int, code: int, blocked_detail: str
) -> None:
    """Retain HTTP headers and issued trace IDs while keeping request and exception details private."""
    headers = {'X-Request-ID': '00000000000000000000000000000000'}
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        response = await client.get(f'{_PREFIX}{path}', headers=headers)

    assert response.status_code == status
    assert response.json()['code'] == code
    assert response.json()['success'] is False
    assert response.json()['data'] is None
    assert blocked_detail not in response.text
    if status == 401:
        assert response.headers['www-authenticate'] == 'Bearer'
    if path.startswith(('/unauthorized', '/validated', '/asserted')):
        trace_id = response.headers['x-request-id']
        assert response.json()['trace_id'] == trace_id
        assert trace_id != headers['X-Request-ID']
