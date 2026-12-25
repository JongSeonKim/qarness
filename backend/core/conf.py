import os
import re

from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, PositiveFloat, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.core.origin import normalized_origin
from backend.core.path_conf import ENV_FILE_PATH


def display_address(host: str, port: int | None) -> str:
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'
    return host if port is None else f'{host}:{port}'


class Settings(BaseSettings):
    """Deployment settings read from the environment and `backend/.env`."""

    model_config = SettingsConfigDict(
        hide_input_in_errors=True,
        env_file=None if os.getenv('TEST_ENV') == 'true' else ENV_FILE_PATH,
        env_file_encoding='utf-8',
        extra='ignore',
    )

    @classmethod
    def from_environment(cls) -> Settings:
        # BaseSettings supplies required fields from the configured settings sources.
        return cls()

    ##################################################
    # HTTP
    ##################################################

    # FastAPI
    FASTAPI_TITLE: str = 'qarness-web'
    FASTAPI_DESCRIPTION: str = 'qarness-web QA 하네스 컨트롤러'
    FASTAPI_API_V1_PATH: str = '/api/v1'
    FASTAPI_DOCS_URL: str = '/docs'
    FASTAPI_REDOC_URL: str = '/redoc'
    FASTAPI_OPENAPI_URL: str | None = '/openapi'
    # CORS
    MIDDLEWARE_CORS: bool = True
    CORS_ALLOWED_ORIGINS: list[str] = [
        'http://127.0.0.1:59010',
        'http://localhost:5173',
    ]
    CORS_EXPOSE_HEADERS: list[str] = ['X-Request-ID', 'Retry-After']

    # Per-worker request caps, including separate classes for external I/O and WebSockets.
    REQUEST_CONCURRENCY_LIMIT: int = Field(default=64, ge=0)
    REQUEST_CONCURRENCY_IO_LIMIT: int = Field(default=32, gt=0)
    REQUEST_CONCURRENCY_WEBSOCKET_LIMIT: int = Field(default=64, ge=0)
    REQUEST_CONCURRENCY_QUEUE_LIMIT: int = Field(default=400, ge=0)
    REQUEST_CONCURRENCY_QUEUE_TIMEOUT_SECONDS: PositiveFloat = 1.0

    # Where the built web screen is; a path relative to the repository root.
    FRONTEND_DIST_DIR: Path | None = None
    PUBLIC_ORIGIN: str = ''
    WEB_HOST: str = '127.0.0.1'
    # The header in which the proxy in front of this deployment writes the visitor's address. Set it only when
    # every request passes that proxy and it replaces a value the visitor sent. Empty ignores such headers.
    CLIENT_IP_HEADER: str = Field(default='', pattern=r'^[A-Za-z0-9-]*$')

    ##################################################
    # Agent execution
    ##################################################

    # While off, automatic review is held: it is judged as review_held and never dispatched.
    REVIEW_DISPATCH_ENABLED: bool = False
    # How many TC runs one person may hold at once across all projects. Lowering it leaves what is held in place.
    PERSON_TC_LIMIT: int = Field(default=4, ge=1)

    ##################################################
    # Instance
    ##################################################

    # Names this deployment in /status.
    INSTANCE_ID: str = Field(min_length=1)
    # The source revision the running code was built from, reported by /status. The image bakes in the value
    # its build was given; a process run from a checkout sets it in its environment.
    BUILD_COMMIT: str = Field(min_length=1)
    INSTALL_GUIDE_URL: str | None = Field(default=None, validation_alias='QARNESS_INSTALL_GUIDE_URL', repr=False)
    INSTALL_GUIDE_AUDIT_FILE: Path | None = Field(default=None, validation_alias='QARNESS_INSTALL_GUIDE_AUDIT_FILE')
    INSTALL_GUIDE_OPERATOR: str | None = Field(
        default=None, validation_alias='QARNESS_INSTALL_GUIDE_OPERATOR', repr=False
    )
    INSTALL_GUIDE_CHANGE_ID: UUID | None = Field(default=None, validation_alias='QARNESS_INSTALL_GUIDE_CHANGE_ID')
    SUT_SECRET_DIRECTORY: Path = Path('/run/secrets')
    SUT_SECRET_VERSIONS: dict[str, UUID] = Field(default_factory=dict)
    DEPLOYMENT_CHANNEL: Literal['test', 'production'] = 'test'

    ##################################################
    # Evidence storage
    ##################################################

    EVIDENCE_MAX_BYTES: int = Field(default=50 * 1024 * 1024, gt=0)
    S3_ENDPOINT_URL: str = 'http://127.0.0.1:59012'
    S3_REGION: str = 'us-east-1'
    S3_BUCKET: str = 'qarness-web-evidence'
    S3_ACCESS_KEY_ID: SecretStr | None = Field(default=None, repr=False)
    S3_SECRET_ACCESS_KEY: SecretStr | None = Field(default=None, repr=False)

    ##################################################
    # Runs
    ##################################################

    RUN_INACTIVITY_MINUTES: int = Field(default=30, ge=1)
    RUN_MAX_CONCURRENT_PER_USER: int = Field(default=4, ge=1, le=16)

    ##################################################
    # Authentication
    ##################################################

    JWT_SIGNING_KEY: SecretStr | None = Field(default=None, repr=False)
    JWT_PREVIOUS_SIGNING_KEY: SecretStr | None = Field(default=None, repr=False)
    JWT_ACCESS_MINUTES: int = Field(default=15, ge=1, le=60)
    JWT_REFRESH_DAYS: int = Field(default=7, ge=1, le=30)
    JWT_SESSION_MAX_DAYS: int = Field(default=30, ge=7, le=90)
    API_TOKEN_LAST_USED_THROTTLE_SECONDS: int = Field(default=60, ge=0)
    COOKIE_SECURE: bool = False

    @property
    def console_api_path(self) -> str:
        return self.FASTAPI_API_V1_PATH + '/console'

    def is_console_path(self, path: str) -> bool:
        return path.startswith(self.console_api_path + '/')

    @field_validator('PUBLIC_ORIGIN')
    @classmethod
    def public_origin(cls, value: str) -> str:
        if not value:
            return ''
        origin = normalized_origin(value)
        if origin is None:
            raise ValueError('PUBLIC_ORIGIN requires an HTTP(S) origin')
        return origin

    @model_validator(mode='after')
    def validate_public_deployment(self) -> Self:
        if self.PUBLIC_ORIGIN and not re.fullmatch(r'[0-9a-f]{40}', self.BUILD_COMMIT):
            raise ValueError('PUBLIC_ORIGIN requires a full lowercase BUILD_COMMIT')
        if self.PUBLIC_ORIGIN.startswith('https://') and not self.COOKIE_SECURE:
            raise ValueError('HTTPS PUBLIC_ORIGIN requires COOKIE_SECURE=true')
        if self.PUBLIC_ORIGIN.startswith('https://') and self.DATABASE_SSL_CA_FILE is None:
            raise ValueError('HTTPS PUBLIC_ORIGIN requires DATABASE_SSL_CA_FILE')
        if self.DATABASE_SCHEMA != 'public' and self.DATABASE_SSL_CA_FILE is None:
            raise ValueError('A non-default DATABASE_SCHEMA requires DATABASE_SSL_CA_FILE')
        return self

    @field_validator('WEB_HOST')
    @classmethod
    def local_web_host(cls, value: str, info: ValidationInfo) -> str:
        """Accept a localhost DNS name or a loopback IP as the SPA redirect destination."""
        if info.data.get('PUBLIC_ORIGIN'):
            return ''
        if len(value) > 253:
            raise ValueError('WEB_HOST exceeds 253 characters')
        if re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*localhost', value, re.IGNORECASE | re.ASCII):
            return value
        host = value[1:-1] if value.startswith('[') and value.endswith(']') else value
        address = ip_address(host)
        if not address.is_loopback or '%' in host:
            raise ValueError('WEB_HOST requires a loopback hostname or address')
        return display_address(str(address), None)

    @field_validator('JWT_PREVIOUS_SIGNING_KEY', mode='before')
    @classmethod
    def optional_previous_key(cls, value: object) -> object:
        return value or None

    def validate_signing_keys(self) -> None:
        for name, secret in [
            ('JWT_SIGNING_KEY', self.JWT_SIGNING_KEY),
            ('JWT_PREVIOUS_SIGNING_KEY', self.JWT_PREVIOUS_SIGNING_KEY),
        ]:
            if secret is None and name == 'JWT_PREVIOUS_SIGNING_KEY':
                continue
            value = secret.get_secret_value() if secret else ''
            if value != value.strip() or len(value.encode()) < 32:
                raise ValueError(f'{name} requires at least 32 bytes and no surrounding whitespace')
        if self.JWT_PREVIOUS_SIGNING_KEY == self.JWT_SIGNING_KEY:
            raise ValueError('JWT signing keys must differ')

    ##################################################
    # Database (PostgreSQL)
    ##################################################

    DATABASE_HOST: str
    DATABASE_PORT: int
    DATABASE_USER: str
    DATABASE_PASSWORD: str = Field(repr=False)
    DATABASE_NAME: str
    DATABASE_SSL_CA_FILE: Path | None = None
    DATABASE_SCHEMA: str = Field(default='public', pattern=r'^[a-z_][a-z0-9_]{0,62}$')

    DATABASE_ECHO: bool = False
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_POOL_TIMEOUT: int = 30
    DATABASE_POOL_RECYCLE: int = 3600

    ##################################################
    # Logging and observability
    ##################################################

    LOG_FORMAT: str = (
        '<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</> | <lvl>{level: <8}</> | <cyan>{request_id}</> | <lvl>{message}</>'
    )
    LOG_STD_LEVEL: str = 'INFO'
    LOG_FILE_ENABLE: bool = True
    LOG_FILE_ACCESS_LEVEL: str = 'INFO'
    LOG_FILE_ERROR_LEVEL: str = 'ERROR'
    LOG_ACCESS_FILENAME: str = 'access.log'
    LOG_ERROR_FILENAME: str = 'error.log'

    TRACE_ID_LOG_LENGTH: int = 32
    TRACE_ID_LOG_DEFAULT_VALUE: str = '-'

    # Time
    DATETIME_TIMEZONE: str = 'Asia/Seoul'


@lru_cache
def get_settings() -> Settings:
    return Settings.from_environment()


settings = get_settings()
