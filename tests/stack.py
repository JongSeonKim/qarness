"""시험용 CI 스택(deploy/ci/compose.yaml)의 접속 정보와 설정 생성.

값은 CI 스택의 시험 전용 값이다. 포트는 QW_TEST_DB_PORT, QW_TEST_S3_PORT로 바꿀 수 있다.
"""

import base64
import os
import secrets

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import httpx

from backend.core.conf import Settings
from backend.core.registrar import create_app

if TYPE_CHECKING:
    import uuid

    from collections.abc import AsyncIterator
    from pathlib import Path

    from fastapi import FastAPI

DB_HOST = os.environ.get('QW_TEST_DB_HOST', '127.0.0.1')
DB_PORT = int(os.environ.get('QW_TEST_DB_PORT', '59432'))
DB_USER = 'qarness_web_ci'
DB_PASSWORD = 'ci-only-db-password'
DB_ADMIN_DATABASE = 'qarness_web_ci'
S3_ENDPOINT = f'http://127.0.0.1:{os.environ.get("QW_TEST_S3_PORT", "59333")}'
BUCKET = 'qarness-web-evidence'
DECOY_BUCKET = 'legacy-evidence'
APP_IDENTITY = 'ci-app'
DECOY_IDENTITY = 'ci-legacy'
CONSOLE_ORIGIN = 'https://127.0.0.1:59010'
OWNER_EMAIL = 'owner@example.com'
OWNER_PASSWORD = 'Synthetic1!'


def write_secret(path: Path, value: str) -> Path:
    """비밀 파일을 0600으로 적는다."""
    path.write_text(value + '\n', encoding='utf-8')
    path.chmod(0o600)
    return path


def new_setup_secret(path: Path) -> bytes:
    """`path`에 새 설정 비밀을 적고 원래 32바이트를 돌려준다."""
    raw = secrets.token_bytes(32)
    write_secret(path, base64.urlsafe_b64encode(raw).rstrip(b'=').decode())
    return raw


def make_settings(
    secret_dir: Path,
    *,
    database: str,
    instance_id: uuid.UUID,
    bucket: str = BUCKET,
    db_port: int = DB_PORT,
    identity: str = APP_IDENTITY,
) -> Settings:
    """CI 스택을 가리키는 설정. 비밀 파일은 `secret_dir`에 새로 적는다."""
    secret_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        INSTANCE_ID=instance_id,
        PUBLIC_ORIGIN='http://127.0.0.1:59010',
        DATABASE_HOST=DB_HOST,
        DATABASE_PORT=db_port,
        DATABASE_USER=DB_USER,
        DATABASE_NAME=database,
        DATABASE_PASSWORD_FILE=write_secret(secret_dir / 'db_password', DB_PASSWORD),
        DATABASE_CONNECT_TIMEOUT_SECONDS=2,
        S3_ENDPOINT_URL=S3_ENDPOINT,
        S3_BUCKET=bucket,
        S3_ACCESS_KEY_ID_FILE=write_secret(secret_dir / 's3_access_key', f'{identity}-access'),
        S3_SECRET_ACCESS_KEY_FILE=write_secret(secret_dir / 's3_secret_key', f'{identity}-secret'),
        JWT_SIGNING_KEY_FILE=write_secret(secret_dir / 'jwt_signing_key', secrets.token_urlsafe(48)),
    )


@asynccontextmanager
async def running_app(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """앱의 시작·종료 단계를 실제로 거치며 HTTP로 부르는 클라이언트."""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:59010') as client:
            yield client


def console_client(app: FastAPI, source: str = '192.0.2.1') -> httpx.AsyncClient:
    """보안 쿠키와 Origin을 사용하는 콘솔 시험 클라이언트."""
    transport = httpx.ASGITransport(app=app, client=(source, 12345))
    return httpx.AsyncClient(transport=transport, base_url=CONSOLE_ORIGIN, headers={'Origin': CONSOLE_ORIGIN})
