from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from backend.core import registrar

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI

pytestmark = pytest.mark.api


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Build the production app without resetting the test runner's log handlers."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    return registrar.register_app()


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
    monkeypatch.setattr(registrar.installation, 'read_entry_state', AsyncMock(return_value='ready'))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        assert (await client.get('/assets/app.js')).text == 'export {};'
        assert (await client.get('/favicon.svg')).text == '<svg/>'
        head = await client.head('/favicon.svg')
        assert head.status_code == 200
        assert head.content == b''
        for path in ('/assets/missing.js', '/assets/outside.txt', '/favicon.ico', '/index.html'):
            assert (await client.get(path)).status_code == 404


async def test_readiness_reports_unknown_installation_as_unavailable(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed on an unexpected error from the installation adapter."""
    failure = Mock(side_effect=KeyError('private configuration detail'))
    monkeypatch.setattr(registrar.installation, 'async_db_session', failure)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        get = await client.get('/ready')
        head = await client.head('/ready')

    assert get.status_code == head.status_code == 503
    assert get.json() == {'state': 'unavailable'}
    assert failure.call_count == 2
    assert head.content == b''
    assert get.headers['cache-control'] == head.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize(
    ('state', 'status', 'code'), [('admin_required', 409, 'ADMIN_REQUIRED'), ('unavailable', 503, 'UNAVAILABLE')]
)
async def test_gate_blocks_api_before_routing_or_body_validation(
    state: str, status: int, code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply the installation gate before request processing on both API path forms."""
    from backend.common.response.contract_error import ContractError

    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.installation, 'read_entry_state', AsyncMock(return_value=state))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        exact = await client.get('/api')
        invalid = await client.post('/api/v1/console/login', content=b'not JSON')
        head = await client.head('/api/v1/console/login')
        preflight = await client.options(
            '/api/v1/console/login',
            headers={'Origin': 'http://127.0.0.1:59010', 'Access-Control-Request-Method': 'POST'},
        )
        other = await client.post('/settings/help')
    assert exact.status_code == invalid.status_code == head.status_code == preflight.status_code == status
    error = ContractError.model_validate(invalid.json())
    assert error.code == code
    assert error.retryable == (status == 503)
    assert head.content == b''
    assert head.headers['cache-control'] == 'no-store'
    assert other.status_code == (404 if status == 409 else 503)


async def test_help_bypasses_installation_state_and_preserves_safe_query(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep public help reachable without storage and ignore the reserved route query key."""
    state = AsyncMock(side_effect=AssertionError('Public help queried installation'))
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', tmp_path)
    monkeypatch.setattr(registrar.installation, 'read_entry_state', state)
    (tmp_path / 'help.html').write_text('<h1>도움말</h1>')
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=registrar.register_app()), base_url='http://test'
    ) as client:
        page = await client.get('/settings/help?installGuideUrl=https://other.example.org')
        head = await client.head('/settings/help')
        alias = await client.get('/help?%72oute=//other.example.org&next=//other.example.org&value=%2f+%20')
    assert page.status_code == head.status_code == 200
    assert page.text == '<h1>도움말</h1>'
    assert head.content == b''
    assert 'set-cookie' not in page.headers
    assert alias.status_code == 308
    assert alias.headers['location'] == '/settings/help?next=//other.example.org&value=%2f+%20'
    assert alias.content == b''
    state.assert_not_awaited()
