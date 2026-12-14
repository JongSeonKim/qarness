"""설정이 시작 단계에서 위험한 배포 값을 거절하는지 확인한다."""

import uuid

from typing import TYPE_CHECKING

import pytest

from pydantic import ValidationError

from tests import stack

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _settings(tmp_path: Path, **overrides: object) -> None:
    settings = stack.make_settings(tmp_path, database='unused', instance_id=uuid.uuid4())
    type(settings).model_validate(settings.model_dump() | overrides)


@pytest.mark.parametrize(
    'origin',
    ['http://127.0.0.1:59010', 'http://localhost:59010', 'http://[::1]:59010', 'https://qa.example.com'],
)
def test_public_origin_accepts_https_or_loopback(tmp_path: Path, origin: str) -> None:
    """https origin이나 루프백 http origin은 받는다."""
    _settings(tmp_path, PUBLIC_ORIGIN=origin)


@pytest.mark.parametrize(
    'origin',
    [
        'http://qa.example.com',
        'http://10.0.0.5:59010',
        'https://qa.example.com/app',
        'ftp://127.0.0.1',
        'qa.example.com',
    ],
)
def test_public_origin_rejects_plain_http_off_loopback(tmp_path: Path, origin: str) -> None:
    """루프백이 아닌 http origin과 origin이 아닌 값은 시작 단계에서 거절한다."""
    with pytest.raises(ValidationError):
        _settings(tmp_path, PUBLIC_ORIGIN=origin)


def test_short_jwt_key_is_rejected_without_echoing_it(tmp_path: Path) -> None:
    """32바이트보다 짧은 JWT 키는 거절하고, 오류 메시지에 키 값을 넣지 않는다."""
    key = stack.write_secret(tmp_path / 'short_key', 'k' * 31)

    with pytest.raises(ValidationError) as raised:
        _settings(tmp_path, JWT_SIGNING_KEY_FILE=key)

    assert 'k' * 31 not in str(raised.value)


def test_instance_id_must_be_uuid4(tmp_path: Path) -> None:
    """인스턴스 ID는 UUID v4여야 한다."""
    with pytest.raises(ValidationError):
        _settings(tmp_path, INSTANCE_ID=uuid.uuid1())


def test_missing_secret_file_is_rejected(tmp_path: Path) -> None:
    """비밀 파일이 없으면 시작하지 않는다."""
    with pytest.raises(ValidationError):
        _settings(tmp_path, DATABASE_PASSWORD_FILE=tmp_path / 'absent')
