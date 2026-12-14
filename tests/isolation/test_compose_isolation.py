"""로컬·CI Compose 설정과 서버 식별 값이 옛 58010 스택과 겹치지 않는지 `docker compose config` 출력으로 확인한다."""

import json
import os
import shutil
import subprocess
import uuid

from pathlib import Path
from typing import Any

import pytest

from backend.core import conf

pytestmark = pytest.mark.isolation

ROOT = Path(__file__).resolve().parents[2]

# 옛 스택(qarness-controller)의 값. 계획 §2.3 표.
LEGACY_PROJECT = 'qarness-controller'
LEGACY_PORTS = {58010, 58011, 58012, 58020, 58021, 58022, 55432, 55000}
LEGACY_VOLUMES = {'controller_postgres_data', 'controller_seaweedfs_data'}
LEGACY_BUCKETS = {'qarness-evidence', 'qarness-test'}
LEGACY_COOKIES = {'qarness_access', 'qarness_refresh'}
LEGACY_AUDIENCE = 'qarness:console'
LEGACY_ISSUER_PREFIX = 'qarness:'


def _compose() -> list[str]:
    for command in (['docker', 'compose'], ['docker-compose']):
        if (
            shutil.which(command[0])
            and subprocess.run([*command, 'version'], capture_output=True, check=False).returncode == 0
        ):
            return command
    pytest.fail('docker compose CLI가 필요합니다')


def _config(compose_file: str, tmp_path: Path) -> dict[str, Any]:
    env = {name: value for name, value in os.environ.items() if not name.startswith('QW_')} | {
        'QW_LOCAL_CONFIG_DIR': str(tmp_path / 'config'),
        'QW_INSTANCE_ID': str(uuid.uuid4()),
    }
    result = subprocess.run(
        [*_compose(), '-f', str(ROOT / compose_file), 'config', '--format', 'json'],
        capture_output=True,
        check=True,
        env=env,
        text=True,
    )
    return json.loads(result.stdout)


def _published_ports(config: dict[str, Any]) -> set[int]:
    return {int(port['published']) for service in config['services'].values() for port in service.get('ports', [])}


def _host_ips(config: dict[str, Any]) -> set[str]:
    return {port.get('host_ip', '') for service in config['services'].values() for port in service.get('ports', [])}


@pytest.mark.parametrize(
    ['compose_file', 'project', 'ports'],
    [
        ['deploy/local/compose.yaml', 'qarness-web-local', {59010, 59011, 59012}],
        ['deploy/ci/compose.yaml', 'qarness-web-ci', {59432, 59333}],
    ],
)
def test_compose_names_and_ports_differ_from_legacy(
    tmp_path: Path, compose_file: str, project: str, ports: set[int]
) -> None:
    """프로젝트 이름과 루프백 포트가 새 값이고 옛 스택의 이름·포트와 겹치지 않는다."""
    config = _config(compose_file, tmp_path)

    assert config['name'] == project != LEGACY_PROJECT
    assert _published_ports(config) == ports
    assert not ports & LEGACY_PORTS
    assert _host_ips(config) == {'127.0.0.1'}


def test_local_stack_volumes_bucket_and_secrets_are_its_own(tmp_path: Path) -> None:
    """로컬 스택의 볼륨, 버킷, 비밀 파일 위치가 새 값이며 비밀은 환경 변수가 아니라 파일로만 들어간다."""
    config = _config('deploy/local/compose.yaml', tmp_path)
    api = config['services']['api']
    environment: dict[str, str] = api['environment']

    assert set(config['volumes']) == {'qarness_web_pg', 'qarness_web_s3'}
    assert {volume['name'] for volume in config['volumes'].values()}.isdisjoint(LEGACY_VOLUMES)
    assert environment['QW_S3_BUCKET'] == conf.DEFAULT_BUCKET
    assert conf.DEFAULT_BUCKET not in LEGACY_BUCKETS
    assert {secret['file'] for secret in config['secrets'].values()} <= {
        str(tmp_path / 'config' / 'secrets' / name)
        for name in [
            'db_password',
            'jwt_signing_key',
            's3_admin_access_key',
            's3_admin_secret_key',
            's3_app_access_key',
            's3_app_secret_key',
            'setup_secret',
        ]
    }
    secret_settings = [name for name in environment if 'PASSWORD' in name or 'SECRET' in name or 'KEY' in name]
    assert secret_settings
    assert all(
        name.endswith('_FILE') and environment[name].startswith('/run/qarness-secrets/') for name in secret_settings
    )


def test_entrypoint_copies_secrets_to_tmpfs(tmp_path: Path) -> None:
    """CI 컨테이너의 앱 사용자가 tmpfs에 복사된 0400 비밀 파일을 읽는다."""
    source = tmp_path / 'test-secret'
    source.write_text('entrypoint-test-fixture', encoding='utf-8')
    source.chmod(0o600)
    env = os.environ | {'QW_CI_ENTRYPOINT_TEST_SECRET': str(source)}
    compose = [
        *_compose(),
        '-p',
        'qarness-web-ci',
        '-f',
        str(ROOT / 'deploy/ci/compose.yaml'),
        '--profile',
        'entrypoint-test',
    ]
    subprocess.run([*compose, 'build', 'api'], check=True, env=env)
    check_mount = """
        target=/run/qarness-secrets
        test "$(stat -f -c '%T' "$target")" = tmpfs
        test "$(stat -c '%a:%u:%g' "$target")" = 700:10001:10001
        test "$(stat -c '%a:%u:%g' "$target/qw_db_password")" = 400:10001:10001
        test "$(cat "$target/qw_db_password")" = entrypoint-test-fixture
    """
    for service in ('api', 'init'):
        subprocess.run(
            [*compose, 'run', '--rm', '--no-deps', service, 'sh', '-ec', check_mount],
            check=True,
            env=env,
        )


def test_cookie_and_token_identity_differ_from_legacy() -> None:
    """쿠키 이름과 JWT issuer·audience가 옛 스택 형식과 다르다."""
    assert {conf.ACCESS_COOKIE, conf.REFRESH_COOKIE} == {'__Host-qw_access', '__Host-qw_refresh'}
    assert not {conf.ACCESS_COOKIE, conf.REFRESH_COOKIE} & LEGACY_COOKIES
    assert conf.JWT_AUDIENCE != LEGACY_AUDIENCE
    assert conf.JWT_ISSUER_PREFIX == 'qarness-web:'
    assert not conf.JWT_ISSUER_PREFIX.startswith(LEGACY_ISSUER_PREFIX)
