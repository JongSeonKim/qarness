"""서버 설정.

값은 `QW_` 접두사가 붙은 환경 변수에서 읽는다. 비밀(DB 암호, S3 자격, JWT 키)은 환경 변수에 직접 두지 않고
`*_FILE` 설정이 가리키는 파일에서 읽는다. 로컬 스택은 Compose `secrets:`로 이 파일을 넣는다.

옛 58010 스택과 이름이 겹치지 않게 한다. 쿠키 이름, JWT issuer와 audience, 버킷 기본값은 새 값으로 고정한다.
"""

from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, PrivateAttr, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

ACCESS_COOKIE = '__Host-qw_access'
REFRESH_COOKIE = '__Host-qw_refresh'
JWT_ISSUER_PREFIX = 'qarness-web:'
JWT_AUDIENCE = 'qarness-web:console'
DEFAULT_BUCKET = 'qarness-web-evidence'
MIN_JWT_KEY_BYTES = 32


class SecretFileError(ValueError):
    """비밀 파일을 읽을 수 없거나 형식이 맞지 않다. 메시지에 파일 내용은 넣지 않는다."""


def read_secret_file(path: Path, setting: str) -> SecretStr:
    """비밀 파일 한 개를 읽는다. 끝의 줄바꿈 하나만 떼고, 비었거나 앞뒤에 공백이 있으면 거절한다."""
    try:
        raw = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise SecretFileError(f'{setting}: 비밀 파일을 읽을 수 없습니다 ({type(exc).__name__})') from None
    value = raw.removesuffix('\n').removesuffix('\r')
    if not value:
        raise SecretFileError(f'{setting}: 비밀 파일이 비어 있습니다')
    if value != value.strip():
        raise SecretFileError(f'{setting}: 비밀 값 앞뒤에 공백이 있습니다')
    return SecretStr(value)


def _is_loopback(host: str) -> bool:
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_public_origin(value: str) -> str:
    """`scheme://host[:port]` 형식만 받는다. 루프백이 아닌 호스트는 https여야 한다."""
    parts = urlsplit(value.strip())
    if parts.scheme not in {'http', 'https'} or not parts.hostname:
        raise ValueError('PUBLIC_ORIGIN은 http(s) origin이어야 합니다')
    if parts.path not in {'', '/'} or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError('PUBLIC_ORIGIN에는 경로, 질의, 사용자 정보를 넣지 않습니다')
    try:
        port = parts.port
    except ValueError:
        raise ValueError('PUBLIC_ORIGIN의 포트가 올바르지 않습니다') from None
    if port == 0:
        raise ValueError('PUBLIC_ORIGIN의 포트가 올바르지 않습니다')
    host = parts.hostname.lower()
    if parts.scheme != 'https' and not _is_loopback(host):
        raise ValueError('루프백이 아닌 PUBLIC_ORIGIN은 https여야 합니다')
    netloc = f'[{host}]' if ':' in host else host
    if port is not None:
        netloc = f'{netloc}:{port}'
    return f'{parts.scheme}://{netloc}'


class Settings(BaseSettings):
    """배포 설정. 만들 때 비밀 파일까지 읽고 검사하므로, 잘못된 설정이면 서버와 초기화 명령이 시작하지 않는다."""

    model_config = SettingsConfigDict(env_prefix='QW_', extra='ignore', hide_input_in_errors=True)

    # 이 배포의 인스턴스. 처음 초기화할 때 installation.instance_id에 고정되며, 다르면 시작하지 않는다.
    INSTANCE_ID: UUID
    PUBLIC_ORIGIN: str
    # 실행 중인 코드를 빌드한 source revision. /health가 알려 준다.
    BUILD_COMMIT: str = Field(default='unknown', min_length=1)

    DATABASE_HOST: str = '127.0.0.1'
    DATABASE_PORT: int = 59011
    DATABASE_USER: str = 'qarness_web'
    DATABASE_NAME: str = 'qarness_web'
    DATABASE_PASSWORD_FILE: Path
    DATABASE_POOL_SIZE: int = Field(default=5, ge=1)
    DATABASE_MAX_OVERFLOW: int = Field(default=10, ge=0)
    DATABASE_CONNECT_TIMEOUT_SECONDS: float = Field(default=5, gt=0)

    S3_ENDPOINT_URL: str = 'http://127.0.0.1:59012'
    S3_REGION: str = 'us-east-1'
    S3_BUCKET: str = Field(default=DEFAULT_BUCKET, min_length=3, max_length=63)
    S3_ACCESS_KEY_ID_FILE: Path
    S3_SECRET_ACCESS_KEY_FILE: Path

    JWT_SIGNING_KEY_FILE: Path

    # /ready 검사 전체에 주는 시간.
    READY_TIMEOUT_SECONDS: float = Field(default=5, gt=0)

    _database_password: SecretStr = PrivateAttr()
    _s3_access_key_id: SecretStr = PrivateAttr()
    _s3_secret_access_key: SecretStr = PrivateAttr()
    _jwt_signing_key: SecretStr = PrivateAttr()

    @classmethod
    def from_environment(cls) -> Settings:
        # 필수 값은 환경 변수에서 채운다.
        return cls()  # pyright: ignore[reportCallIssue]

    @field_validator('INSTANCE_ID')
    @classmethod
    def instance_uuid4(cls, value: UUID) -> UUID:
        if value.version != 4:
            raise ValueError('INSTANCE_ID는 UUID v4여야 합니다')
        return value

    @field_validator('PUBLIC_ORIGIN')
    @classmethod
    def public_origin(cls, value: str) -> str:
        return normalize_public_origin(value)

    @model_validator(mode='after')
    def load_secrets(self) -> Self:
        self._database_password = read_secret_file(self.DATABASE_PASSWORD_FILE, 'DATABASE_PASSWORD_FILE')
        self._s3_access_key_id = read_secret_file(self.S3_ACCESS_KEY_ID_FILE, 'S3_ACCESS_KEY_ID_FILE')
        self._s3_secret_access_key = read_secret_file(self.S3_SECRET_ACCESS_KEY_FILE, 'S3_SECRET_ACCESS_KEY_FILE')
        key = read_secret_file(self.JWT_SIGNING_KEY_FILE, 'JWT_SIGNING_KEY_FILE')
        if len(key.get_secret_value().encode()) < MIN_JWT_KEY_BYTES:
            raise ValueError(f'JWT 서명 키는 {MIN_JWT_KEY_BYTES}바이트 이상이어야 합니다')
        self._jwt_signing_key = key
        return self

    @property
    def database_password(self) -> SecretStr:
        return self._database_password

    @property
    def s3_access_key_id(self) -> SecretStr:
        return self._s3_access_key_id

    @property
    def s3_secret_access_key(self) -> SecretStr:
        return self._s3_secret_access_key

    @property
    def jwt_signing_key(self) -> SecretStr:
        return self._jwt_signing_key

    @property
    def jwt_issuer(self) -> str:
        return f'{JWT_ISSUER_PREFIX}{self.INSTANCE_ID}'

    @property
    def jwt_audience(self) -> str:
        return JWT_AUDIENCE

    def database_url(self, database: str | None = None) -> URL:
        return URL.create(
            'postgresql+asyncpg',
            username=self.DATABASE_USER,
            password=self.database_password.get_secret_value(),
            host=self.DATABASE_HOST,
            port=self.DATABASE_PORT,
            database=database or self.DATABASE_NAME,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings.from_environment()
