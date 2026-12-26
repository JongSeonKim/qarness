from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import yaml

from backend.core import registrar

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI
    from starlette.types import Receive, Scope, Send

pytestmark = pytest.mark.api


@pytest.fixture
def app(fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Build the production app without resetting the test runner's log handlers."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    return fresh_http_app()


async def test_health_get_and_head_follow_the_public_contract(app: FastAPI) -> None:
    """Expose the build revision through liveness without connecting to the database."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        get = await client.get('/health')
        head = await client.head('/health')

    assert get.status_code == head.status_code == 200
    assert get.json() == {'status': 'ok', 'buildCommit': registrar.settings.BUILD_COMMIT}
    assert head.content == b''


async def test_only_public_build_files_are_served(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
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
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value='ready'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh_http_app()), base_url='http://test') as client:
        asset = await client.get('/assets/app.js')
        assert asset.text == 'export {};'
        assert 'cache-control' not in asset.headers
        assert 'accept-encoding' not in asset.headers.get('vary', '').lower()
        favicon = await client.get('/favicon.svg')
        assert favicon.text == '<svg/>'
        assert 'cache-control' not in favicon.headers
        head = await client.head('/favicon.svg')
        assert head.status_code == 200
        assert head.content == b''
        assert (await client.get('/')).headers['cache-control'] == 'no-store'
        for path in ('/assets/missing-AB12cd_3.js', '/assets/outside.txt', '/favicon.ico', '/index.html'):
            missing = await client.get(path)
            assert missing.status_code == 404
            assert 'cache-control' not in missing.headers


async def test_build_asset_encodings_have_separate_validators_and_ranges(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Negotiate a sidecar without leaking its URL or mixing byte ranges and cached representations."""
    assets = tmp_path / 'assets'
    assets.mkdir()
    name = 'console-AB12cd_3.js'
    source = b'export const answer = 42;\n' * 10
    brotli = bytes.fromhex('1b0301f81d07762cf88d1bcd6436ad1564687674cf98db9b0499a3cb4268992d53e8c7249f105ec730127200')
    (assets / name).write_bytes(source)
    (assets / f'{name}.br').write_bytes(brotli)
    (assets / 'console-AB12cd_3.css').write_text('body {}')

    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', tmp_path)
    monkeypatch.setattr(registrar.settings, 'MIDDLEWARE_CORS', True)
    app = fresh_http_app()
    path = f'/assets/{name}'
    cache = 'public, max-age=31536000, immutable'
    origin = 'http://127.0.0.1:59010'
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url='http://test', headers={'Origin': origin}
    ) as client:
        identity = await client.get(path, headers={'Accept-Encoding': '*;q=1, br;q=0'})
        assert identity.status_code == 200
        assert identity.content == source
        assert 'content-encoding' not in identity.headers

        async with client.stream('GET', path, headers={'Accept-Encoding': 'gzip, BR;q=0.8'}) as encoded:
            assert encoded.status_code == 200
            assert encoded.headers['content-encoding'] == 'br'
            assert encoded.headers['content-type'] == identity.headers['content-type']
            assert encoded.headers['content-length'] == str(len(brotli))
            assert b''.join([chunk async for chunk in encoded.aiter_raw()]) == brotli

        assert identity.headers['etag'] != encoded.headers['etag']
        for response, coding in ((identity, 'identity'), (encoded, 'br')):
            tag = response.headers['etag']
            cached = await client.get(path, headers={'Accept-Encoding': coding, 'If-None-Match': tag})
            assert cached.status_code == 304
            assert cached.content == b''
            assert cached.headers['etag'] == tag
            for headers in (response.headers, cached.headers):
                assert headers['cache-control'] == cache
                assert {token.strip().lower() for token in headers['vary'].split(',')} == {'origin', 'accept-encoding'}

        head = await client.head(path, headers={'Accept-Encoding': 'br', 'If-None-Match': identity.headers['etag']})
        assert head.status_code == 200
        assert head.content == b''
        for key in ('etag', 'content-encoding', 'content-type', 'content-length', 'cache-control', 'vary'):
            assert head.headers[key] == encoded.headers[key]

        headers = {'Accept-Encoding': 'br', 'Range': 'bytes=0-3', 'If-Range': encoded.headers['etag']}
        async with client.stream('GET', path, headers=headers) as partial:
            assert partial.status_code == 206
            assert partial.headers['content-range'] == f'bytes 0-3/{len(brotli)}'
            assert partial.headers['cache-control'] == cache
            assert b''.join([chunk async for chunk in partial.aiter_raw()]) == brotli[:4]
        async with client.stream('GET', path, headers=headers | {'If-Range': identity.headers['etag']}) as full:
            assert full.status_code == 200
            assert b''.join([chunk async for chunk in full.aiter_raw()]) == brotli
        async with client.stream('GET', path, headers=headers | {'Range': 'bytes=0-3,8-11'}) as full:
            assert full.status_code == 200
            assert b''.join([chunk async for chunk in full.aiter_raw()]) == brotli

        invalid = await client.get(path, headers=headers | {'Range': 'bytes=1000-'})
        assert invalid.status_code == 416
        assert invalid.headers['content-range'] == f'bytes */{len(brotli)}'
        assert 'cache-control' not in invalid.headers
        assert 'Accept-Encoding' in invalid.headers['vary']

        fallback = await client.get('/assets/console-AB12cd_3.css', headers={'Accept-Encoding': 'br'})
        assert fallback.status_code == 200
        assert fallback.text == 'body {}'
        assert fallback.headers['cache-control'] == cache
        assert 'content-encoding' not in fallback.headers
        assert 'Accept-Encoding' not in fallback.headers['vary']

        hidden = await client.get(f'{path}.br', headers={'Accept-Encoding': 'br'})
        assert hidden.status_code == 404
        assert 'cache-control' not in hidden.headers


async def test_readiness_reports_unknown_instance_as_unavailable(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail closed on an unexpected error from the instance adapter."""
    failure = Mock(side_effect=KeyError('private configuration detail'))
    monkeypatch.setattr(registrar.entry_gate, 'async_db_session', failure)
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
    fresh_http_app: Callable[[], FastAPI], state: str, status: int, code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply the instance gate before request processing on both API path forms."""
    from backend.common.response.contract_error import ContractError

    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value=state))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh_http_app()), base_url='http://test') as client:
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


async def test_help_bypasses_instance_state_and_preserves_safe_query(
    fresh_http_app: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep public help reachable without storage and ignore the reserved route query key."""
    state = AsyncMock(side_effect=AssertionError('Public help queried instance state'))
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'FRONTEND_DIST_DIR', tmp_path)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', state)
    (tmp_path / 'help.html').write_text('<h1>도움말</h1>')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh_http_app()), base_url='http://test') as client:
        page = await client.get('/settings/help?installGuideUrl=https://other.example.org')
        head = await client.head('/settings/help')
        alias = await client.get('/help?%72oute=//other.example.org&next=//other.example.org&value=%2f+%20')
    assert page.status_code == head.status_code == 200
    assert page.text == '<h1>도움말</h1>'
    assert head.content == b''
    assert page.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in page.headers
    assert alias.status_code == 308
    assert alias.headers['location'] == '/settings/help?next=%2F%2Fother.example.org&value=%2F++'
    assert alias.content == b''
    state.assert_not_awaited()


_HELP_ALIAS_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'web_help_alias.yaml').read_text(encoding='utf-8')
)['web_help_alias']


@pytest.mark.parametrize('method', ['GET', 'HEAD'])
@pytest.mark.parametrize(('path', 'location', 'browser_location'), _HELP_ALIAS_VECTORS)
async def test_help_alias_contract_vectors(
    fresh_http_app: Callable[[], FastAPI],
    method: str,
    path: str,
    location: str,
    browser_location: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect to the contract URL in every state and leave fragment inheritance to the browser."""
    lookup = AsyncMock(side_effect=AssertionError('Public alias queried instance state'))
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', lookup)
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh_http_app()), base_url='http://test') as client:
        response = await client.request(method, path)
    assert response.status_code == 308
    assert response.headers['location'] == location
    assert '#' not in response.headers['location']
    _, separator, fragment = path.partition('#')
    assert response.headers['location'] + separator + fragment == browser_location
    assert response.content == b''
    lookup.assert_not_awaited()


async def test_help_alias_percent_encodes_raw_non_ascii_query_bytes(app: FastAPI) -> None:
    """Preserve the bytes of UTF-8 and undecodable input when encoding the redirect query."""

    async def raw_query(scope: Scope, receive: Receive, send: Send) -> None:
        await app({**scope, 'query_string': b'value=\xed\x95\x9c\xff&route=discard'}, receive, send)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=raw_query), base_url='http://test') as client:
        response = await client.get('/help')
    assert response.status_code == 308
    assert response.headers['location'] == '/settings/help?value=%ED%95%9C%FF'


@pytest.mark.parametrize(('state', 'status'), [('admin_required', 404), ('unavailable', 503), ('ready', 200)])
async def test_html_preflight_obeys_entry_gate(
    fresh_http_app: Callable[[], FastAPI], state: str, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply the entry state to CORS preflights on HTML routes."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    monkeypatch.setattr(registrar.settings, 'MIDDLEWARE_CORS', True)
    monkeypatch.setattr(registrar.entry_gate, 'read_entry_state', AsyncMock(return_value=state))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh_http_app()), base_url='http://test') as client:
        response = await client.options(
            '/account', headers={'Origin': 'http://127.0.0.1:59010', 'Access-Control-Request-Method': 'GET'}
        )
    assert response.status_code == status
    assert response.headers['access-control-allow-origin'] == 'http://127.0.0.1:59010'
