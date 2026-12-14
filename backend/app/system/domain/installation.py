"""설치 상태와 일회성 설정 비밀의 규칙."""

import base64
import binascii
import hashlib
import re

from enum import StrEnum

SETUP_SECRET_BYTES = 32
SETUP_SECRET_PATTERN = r'^[A-Za-z0-9_-]{43}$'
_SETUP_SECRET = re.compile(SETUP_SECRET_PATTERN)


class InstallationState(StrEnum):
    pending = 'pending'
    closed = 'closed'


class SetupSecretFormatError(ValueError):
    """설정 비밀이 패딩 없는 base64url 43자(32바이트)가 아니다. 메시지에 비밀을 넣지 않는다."""


def decode_setup_secret(text: str) -> bytes:
    """패딩 없는 base64url 43자를 32바이트로 푼다. 다시 인코딩한 값이 같아야 한다(정규형만 받는다)."""
    if not _SETUP_SECRET.fullmatch(text):
        raise SetupSecretFormatError('설정 비밀은 패딩 없는 base64url 43자여야 합니다')
    try:
        raw = base64.urlsafe_b64decode(text + '=')
    except binascii.Error:
        raise SetupSecretFormatError('설정 비밀을 base64url로 풀 수 없습니다') from None
    if len(raw) != SETUP_SECRET_BYTES or base64.urlsafe_b64encode(raw).rstrip(b'=').decode() != text:
        raise SetupSecretFormatError('설정 비밀은 32바이트의 정규 base64url 표현이어야 합니다')
    return raw


def setup_digest(raw: bytes) -> bytes:
    """DB에는 원문 대신 이 SHA-256 digest만 저장한다."""
    return hashlib.sha256(raw).digest()
