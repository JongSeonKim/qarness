from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI

pytestmark = pytest.mark.api


async def test_missing_v1_path_returns_a_json_404_instead_of_the_console_page(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep unknown PC paths JSON with no-store and never fall back to the SPA document."""
    (tmp_path / 'index.html').write_text('<h1>Console</h1>', encoding='utf-8')
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', str(tmp_path))
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    app = fresh_http_app()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/v1/not-a-route')

    assert response.status_code == 404
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['content-type'].startswith('application/json')
    assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
    assert '<h1>Console</h1>' not in response.text


async def test_daemon_connect_document_restricts_form_action(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Serve the S12 document with its loopback form action policy and no-store."""
    (tmp_path / 'index.html').write_text('<h1>Console</h1>', encoding='utf-8')
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', str(tmp_path))
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    app = fresh_http_app()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/daemon/connect?request=example')

    assert response.status_code == 200
    assert response.text == '<h1>Console</h1>'
    assert response.headers['cache-control'] == 'no-store'
    policy = response.headers['content-security-policy']
    assert "form-action 'self' http://127.0.0.1:*" in policy
    assert 'upgrade-insecure-requests' not in policy


@pytest.mark.parametrize(
    ('method', 'path'),
    [('get', '/v1'), ('post', '/v1/missing'), ('delete', '/v1/registrations/missing')],
)
async def test_unknown_v1_routes_never_fall_back_to_the_console_document(
    method: str,
    path: str,
    fresh_http_app: Callable[[], FastAPI],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Return a non-HTML 404 with no-store for every unknown /v1 method."""
    (tmp_path / 'index.html').write_text('<h1>Console</h1>', encoding='utf-8')
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', str(tmp_path))
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    app = fresh_http_app()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.request(method, path)

    assert response.status_code == 404
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['content-type'].startswith('application/json')
    assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
    assert '<h1>Console</h1>' not in response.text


async def test_wrong_method_on_a_v1_route_returns_a_plain_405_error(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Answer an unsupported method on /v1 with the plain error envelope."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    app = fresh_http_app()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/v1/registrations/prepare')

    assert response.status_code == 405
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['content-type'].startswith('application/json')
    assert response.json() == {'error': {'code': 'invalid_request', 'retryable': False}}
    assert response.headers['allow'] == 'POST'
