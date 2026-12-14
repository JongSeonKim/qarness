"""초기 설정 전 진입 제한(setup_gate)의 경로별 응답. DB 대신 설치 상태를 주입한다."""

from typing import TYPE_CHECKING

import httpx
import pytest

from fastapi import FastAPI

from backend.app.system.domain.installation import InstallationState
from backend.middleware.setup_gate import SetupGate

if TYPE_CHECKING:
    from starlette.applications import Starlette

pytestmark = pytest.mark.unit


class FakeState:
    def __init__(self, state: InstallationState | None) -> None:
        self.state = state
        self.reads = 0

    async def __call__(self, app: Starlette) -> InstallationState | None:
        self.reads += 1
        return self.state


def _client(state: FakeState) -> httpx.AsyncClient:
    app = FastAPI()

    @app.api_route('/{path:path}', methods=['GET', 'HEAD', 'POST'])
    def reached() -> dict[str, str]:
        return {'reached': 'yes'}

    app.add_middleware(SetupGate, read_state=state)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:59010')


@pytest.mark.parametrize(
    ['method', 'path'],
    [
        ['GET', '/ready'],
        ['GET', '/health'],
        ['HEAD', '/health'],
        ['HEAD', '/ready'],
        ['GET', '/setup'],
        ['HEAD', '/setup'],
        ['GET', '/assets/index-abc123.js'],
        ['HEAD', '/favicon.ico'],
        ['POST', '/api/v1/console/setup'],
    ],
)
async def test_allowed_paths_pass_before_setup(method: str, path: str) -> None:
    """설정 대기 중에는 준비 확인, 설정 화면·API, 정적 자산은 통과한다."""
    async with _client(FakeState(InstallationState.pending)) as client:
        response = await client.request(method, path)

    assert response.status_code == 200


@pytest.mark.parametrize(
    ['method', 'path', 'accept'],
    [
        ['GET', '/api/v1/console/projects', 'application/json'],
        ['GET', '/api/v1/console/projects', 'text/html'],
        ['POST', '/api/v1/console/projects', 'application/json'],
        ['GET', '/api/v1/console/setup', 'application/json'],
        ['GET', '/api', 'application/json'],
    ],
)
async def test_other_api_requests_get_setup_required(method: str, path: str, accept: str) -> None:
    """그 밖의 /api/* 요청은 HTML을 원해도 409와 공통 오류 본문 SETUP_REQUIRED를 받는다."""
    async with _client(FakeState(InstallationState.pending)) as client:
        response = await client.request(method, path, headers={'Accept': accept})

    assert response.status_code == 409
    assert response.headers['cache-control'] == 'no-store'
    body = response.json()
    assert set(body) == {'code', 'reason', 'retryable'}
    assert (body['code'], body['retryable']) == ('SETUP_REQUIRED', False)
    assert body['reason']


@pytest.mark.parametrize('path', ['/', '/projects/abc', '/login', '/ready/', '/docs'])
async def test_other_pages_redirect_to_setup(path: str) -> None:
    """그 밖의 화면 경로는 303으로 /setup에 보낸다."""
    async with _client(FakeState(InstallationState.pending)) as client:
        response = await client.get(path, headers={'Accept': 'text/html'})

    assert (response.status_code, response.headers['location']) == (303, '/setup')


async def test_closed_installation_opens_api_and_hides_setup_page() -> None:
    """설정을 마치면 API와 화면이 그대로 통과하고 /setup과 하위 경로는 404다. closed는 한 번만 읽고 기억한다."""
    state = FakeState(InstallationState.closed)
    async with _client(state) as client:
        assert (await client.get('/api/v1/console/projects')).status_code == 200
        assert (await client.get('/projects')).status_code == 200
        assert (await client.get('/setup')).status_code == 404
        assert (await client.get('/setup/anything')).status_code == 404

    assert state.reads == 1


async def test_pending_state_is_read_on_every_request() -> None:
    """설정 전에는 요청마다 상태를 다시 읽으므로 설정이 끝나면 바로 열린다."""
    state = FakeState(InstallationState.pending)
    async with _client(state) as client:
        assert (await client.get('/api/v1/console/projects')).status_code == 409
        state.state = InstallationState.closed
        assert (await client.get('/api/v1/console/projects')).status_code == 200

    assert state.reads == 2


@pytest.mark.parametrize(
    ['method', 'path'],
    [
        ['GET', '/ready'],
        ['HEAD', '/health'],
        ['GET', '/assets/index-abc123.js'],
        ['GET', '/favicon.svg'],
    ],
)
async def test_public_reads_bypass_installation_lookup(method: str, path: str) -> None:
    """상태 검사와 정적 파일은 설치 상태 조회와 무관하게 통과한다."""
    state = FakeState(None)
    async with _client(state) as client:
        assert (await client.request(method, path)).status_code == 200

    assert state.reads == 0


async def test_setup_api_waits_for_known_installation_state() -> None:
    """설치 상태를 읽지 못하면 설정 API도 503을 받고, 대기 상태를 읽으면 통과한다."""
    state = FakeState(None)
    async with _client(state) as client:
        response = await client.post('/api/v1/console/setup')
        assert (response.status_code, response.json()['code']) == (503, 'UNAVAILABLE')
        state.state = InstallationState.pending
        assert (await client.post('/api/v1/console/setup')).status_code == 200
