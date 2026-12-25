from typing import TYPE_CHECKING, Any, Literal
from unittest.mock import AsyncMock

import httpx
import pytest

from fastapi import FastAPI, HTTPException
from jsonschema import Draft202012Validator
from pydantic import BaseModel

from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.api

_PREFIX = '/api/v1/example'
_AUTH_DETAIL = 'credential detail'
_INVALID_COUNT = 'invalid-value'
_ASSERTION_DETAIL = 'invariant detail'
_SERVER_DETAIL = 'internal detail'


class _ValidationEnvelope(BaseModel):
    code: int
    msg: str
    success: Literal[False]
    data: dict[str, Any] | None
    trace_id: str


@pytest.fixture
def app(fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Register test operations through the same assembly path as feature routes."""

    def include_routers(app: FastAPI) -> None:
        @app.get(f'{_PREFIX}/unauthorized')
        def unauthorized() -> None:
            raise HTTPException(401, detail=_AUTH_DETAIL, headers={'WWW-Authenticate': 'Bearer'})

        @app.get(f'{_PREFIX}/validated', responses={422: {'model': _ValidationEnvelope}})
        def validated(count: int) -> int:
            return count

        @app.get(f'{_PREFIX}/asserted')
        def asserted() -> None:
            raise AssertionError(_ASSERTION_DETAIL)

        @app.get(f'{_PREFIX}/crashed')
        def crashed() -> None:
            raise RuntimeError(_SERVER_DETAIL)

    monkeypatch.setattr(registrar, 'include_routers', include_routers)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    return fresh_http_app()


@pytest.mark.parametrize(
    ('path', 'status', 'private_detail'),
    [
        ('/unauthorized', 401, _AUTH_DETAIL),
        (f'/validated?count={_INVALID_COUNT}', 422, _INVALID_COUNT),
        ('/asserted', 500, _ASSERTION_DETAIL),
        ('/crashed', 500, _SERVER_DETAIL),
    ],
)
async def test_error_responses_keep_http_status_and_redact_private_details(
    app: FastAPI, path: str, status: int, private_detail: str
) -> None:
    """Preserve status, authentication headers and server-issued trace IDs while redacting private text."""
    supplied_trace_id = '00000000000000000000000000000000'
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        response = await client.get(f'{_PREFIX}{path}', headers={'X-Request-ID': supplied_trace_id})

    assert response.status_code == status
    assert private_detail not in response.text
    body = response.json()
    if status == 401:
        assert response.headers['www-authenticate'] == 'Bearer'
    if path != '/crashed':
        trace_id = response.headers['x-request-id']
        assert body['trace_id'] == trace_id
        assert trace_id != supplied_trace_id
    if status == 422:
        document = app.openapi()
        documented = document['paths'][f'{_PREFIX}/validated']['get']['responses']['422']
        schema = documented['content']['application/json']['schema']
        components = document['components']
        Draft202012Validator({**schema, 'components': components}).validate(body)
        component = components['schemas'][schema['$ref'].rsplit('/', 1)[-1]]
        assert body.keys() <= component['properties'].keys()
