import asyncio

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import httpx
import pytest
import yaml

from fastapi import Response

from backend.common.response.contract_error import ContractError
from backend.core import registrar
from backend.middleware import access_middleware

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from backend.common.response.openapi import OpenAPIResponses

pytestmark = pytest.mark.api

_VECTORS_PATH = Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'admin_gate.yaml'
_VECTORS = yaml.safe_load(_VECTORS_PATH.read_text(encoding='utf-8'))['admin_gate']
_CONSOLE = '<h1>Console entry</h1>'
_HELP = '<h1>도움말</h1>'


@pytest.mark.parametrize(
    ('state', 'method', 'path', 'status', 'body'),
    [pytest.param(*row, id=f'{row[0]}-{row[1]}-{row[2]}') for row in _VECTORS],
)
async def test_entry_gate_contract_vectors(
    fresh_http_app: Callable[[], FastAPI],
    state: str,
    method: str,
    path: str,
    status: int | str,
    body: str | None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise each admin gate contract vector through the assembled HTTP application."""

    def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
        def delegated_api() -> Response:
            return Response(status_code=202)

        app.add_api_route('/api/v1/console/me', delegated_api, methods=['GET'], name='example_me')
        app.add_api_route('/api/v1/console/session', delegated_api, methods=['DELETE'], name='example_logout')
        app.add_api_route('/api/v1/console/system', delegated_api, methods=['GET'], name='example_system')
        app.add_api_route('/api/v1/console/users', delegated_api, methods=['POST'], name='example_create_user')

    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar, 'include_routers', include_routers)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', tmp_path)
    (tmp_path / 'index.html').write_text(_CONSOLE, encoding='utf-8')
    (tmp_path / 'help.html').write_text(_HELP, encoding='utf-8')
    if state == 'unavailable':
        failed_lookup = Mock(side_effect=KeyError('private deployment detail'))
        monkeypatch.setattr(registrar.entry_gate, 'async_db_session', failed_lookup)
    else:
        monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value=state))

    app = fresh_http_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.request(method, path)

    if status == 'pass':
        if path.startswith('/api/'):
            assert response.status_code == 202
        else:
            assert response.status_code == 200
            assert response.text == (_CONSOLE if method != 'HEAD' else '')
        return

    assert response.status_code == status
    assert response.headers['cache-control'] == 'no-store'
    if method == 'HEAD' or status == 308:
        assert response.content == b''
    if status == 308:
        assert response.headers['location'] == '/settings/help'
    _assert_gate_body(response, method, path, body)


def _assert_gate_body(response: httpx.Response, method: str, path: str, body: str | None) -> None:
    if body is None:
        if method == 'GET' and response.status_code == 503:
            assert '서버 상태를 확인할 수 없습니다' in response.text
    elif path == '/ready':
        assert response.json() == {'state': body}
    elif body == 'admin_required':
        assert '관리자 계정이 없습니다' in response.text
    elif body == 'static_help':
        assert response.text == _HELP
        assert 'set-cookie' not in response.headers
    else:
        error = ContractError.model_validate(response.json())
        assert error.code == body
        assert error.retryable == (response.status_code == 503)


async def test_entry_gate_is_bounded_and_refusals_are_traced(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acquire a request slot before checking the instance and log the refusal with its request ID."""
    entered = asyncio.Event()
    release = asyncio.Event()

    async def blocked_lookup(**_kwargs: object) -> str:
        entered.set()
        await release.wait()
        return 'admin_required'

    read_state = AsyncMock(side_effect=blocked_lookup)
    logged = Mock()
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', read_state)
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(access_middleware.log, 'info', logged)
    monkeypatch.setattr(registrar.settings, 'REQUEST_CONCURRENCY_LIMIT', 1)
    monkeypatch.setattr(registrar.settings, 'REQUEST_CONCURRENCY_QUEUE_LIMIT', 0)

    app = fresh_http_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        first_request = asyncio.create_task(client.get('/api?private=value'))
        try:
            async with asyncio.timeout(2):
                await entered.wait()
                second = await client.get('/api')
        finally:
            release.set()
            first = await first_request

    assert second.status_code == 503
    assert first.status_code == 409
    request_id = first.headers['x-request-id']
    assert UUID(request_id).version == 4
    read_state.assert_awaited_once()
    log_args = logged.call_args.args
    assert (log_args[1], log_args[2], log_args[3], log_args[-1]) == ('GET', '/api', 409, request_id)
