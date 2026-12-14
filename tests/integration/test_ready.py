"""`GET /ready`와 진입 제한을 실제 PostgreSQL·SeaweedFS에 붙은 앱으로 확인한다."""

import uuid

from typing import TYPE_CHECKING

import pytest

from backend.core.registrar import InstanceMismatchError
from backend.scripts.init_stack import init_stack
from tests import stack
from tests.integration.conftest import close_installation

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import asyncpg

    from backend.core.conf import Settings

pytestmark = [pytest.mark.integration, pytest.mark.api]


async def _initialize(settings: Settings, tmp_path: Path) -> None:
    stack.new_setup_secret(secret_file := tmp_path / f'setup_secret_{uuid.uuid4().hex[:6]}')
    await init_stack(settings, secret_file=secret_file)


async def test_empty_stack_reports_setup_required_and_gates_requests(settings: Settings, tmp_path: Path) -> None:
    """초기화 전에는 unavailable, 초기화 뒤에는 setup_required이며, 그동안 다른 API는 409, 화면은 /setup으로 보낸다."""
    async with stack.running_app(settings) as client:
        before = await client.get('/ready')
        assert (before.status_code, before.json()) == (503, {'state': 'unavailable'})

        await _initialize(settings, tmp_path)

        ready = await client.get('/ready')
        assert (ready.status_code, ready.json()) == (200, {'state': 'setup_required'})
        assert ready.headers['cache-control'] == 'no-store'

        api = await client.get('/api/v1/console/projects', headers={'Accept': 'text/html'})
        assert api.status_code == 409
        assert api.json() == {'code': 'SETUP_REQUIRED', 'reason': api.json()['reason'], 'retryable': False}

        page = await client.get('/projects')
        assert (page.status_code, page.headers['location']) == (303, '/setup')


async def test_closed_stack_is_ready_and_hides_setup(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path
) -> None:
    """설정을 마치면 ready이고, API는 진입 제한 없이 라우터로 가며 /setup은 404다."""
    await _initialize(settings, tmp_path)
    await close_installation(pg)

    async with stack.running_app(settings) as client:
        ready = await client.get('/ready')
        assert (ready.status_code, ready.json()) == (200, {'state': 'ready'})
        projects = await client.get('/api/v1/console/projects')
        assert (projects.status_code, projects.json()['code']) == (401, 'SESSION_REQUIRED')
        assert (await client.get('/setup')).status_code == 404


async def test_gate_recovers_when_closed_installation_is_readable_again(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path
) -> None:
    """설치 조회에 실패하면 503을 응답하고, 복구되면 설정 완료 상태의 경로 제한을 적용한다."""
    await _initialize(settings, tmp_path)
    await close_installation(pg)
    api_path = '/api/v1/console/projects'

    async with stack.running_app(settings) as client:
        await pg.execute('ALTER TABLE installation RENAME COLUMN state TO unavailable_state')
        try:
            api = await client.get(api_path)
            assert api.status_code == 503
            assert api.headers['cache-control'] == 'no-store'
            body = api.json()
            assert body == {'code': 'UNAVAILABLE', 'reason': body['reason'], 'retryable': True}
            assert body['reason']

            for path in ('/setup', '/projects'):
                page = await client.get(path, headers={'Accept': 'text/html'})
                assert page.status_code == 503
                assert page.headers['content-type'].startswith('text/html')
                assert page.headers['cache-control'] == 'no-store'
                assert 'location' not in page.headers

            assert (await client.get('/health')).status_code == 200
            ready = await client.get('/ready')
            assert (ready.status_code, ready.json()) == (503, {'state': 'unavailable'})
        finally:
            await pg.execute('ALTER TABLE installation RENAME COLUMN unavailable_state TO state')

        projects = await client.get(api_path)
        assert (projects.status_code, projects.json()['code']) == (401, 'SESSION_REQUIRED')
        assert (await client.get('/projects')).status_code == 404
        assert (await client.get('/setup')).text == 'Not Found'


async def test_instance_mismatch_is_unavailable_and_blocks_startup(
    settings_for: Callable[..., Settings], tmp_path: Path
) -> None:
    """DB의 instance_id가 설정과 다르면 실행 중인 앱의 /ready는 unavailable이고, 새로 시작하는 앱은 시작하지 않는다."""
    mine = settings_for()
    async with stack.running_app(mine) as client:
        await _initialize(settings_for(instance_id=uuid.uuid4()), tmp_path)
        response = await client.get('/ready')
        assert (response.status_code, response.json()) == (503, {'state': 'unavailable'})

    with pytest.raises(InstanceMismatchError):
        async with stack.running_app(mine):
            pass


@pytest.mark.parametrize(
    'overrides',
    [
        {'bucket': 'qarness-evidence'},  # 옛 스택의 버킷 이름
        {'bucket': stack.DECOY_BUCKET},  # 앱 신원에 권한이 없는 버킷
        {'identity': stack.DECOY_IDENTITY},  # 증거 버킷에 권한이 없는 신원
        {'db_port': 1},  # DB에 닿지 않음
    ],
)
async def test_wrong_bucket_or_database_is_unavailable(
    settings_for: Callable[..., Settings], settings: Settings, tmp_path: Path, overrides: dict[str, object]
) -> None:
    """버킷 HEAD가 실패하거나 DB에 닿지 않으면 초기화한 스택이라도 503 unavailable이다."""
    await _initialize(settings, tmp_path)

    async with stack.running_app(settings_for(**overrides)) as client:
        response = await client.get('/ready')

    assert (response.status_code, response.json()) == (503, {'state': 'unavailable'})


@pytest.mark.parametrize(
    'statement',
    [
        "DELETE FROM role_permission WHERE role_code = 'admin' AND permission_code = 'console.user.manage'",
        "UPDATE alembic_version SET version_num = 'ffffffffffff'",
    ],
)
async def test_missing_seed_or_schema_head_is_unavailable(
    settings: Settings, pg: asyncpg.Connection, tmp_path: Path, statement: str
) -> None:
    """시드가 빠지거나 스키마가 head가 아니면 503 unavailable이다."""
    await _initialize(settings, tmp_path)
    await pg.execute(statement)

    async with stack.running_app(settings) as client:
        response = await client.get('/ready')

    assert (response.status_code, response.json()) == (503, {'state': 'unavailable'})
