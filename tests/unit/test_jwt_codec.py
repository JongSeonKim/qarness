from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import jwt
import pytest

from backend.app.user.domain.jwt_codec import ACCESS_TTL, AccessClaims, JwtCodec
from tests.stack import make_settings

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('field', 'value'),
    [
        ('kid', 'other'),
        ('iss', 'qarness-web:other'),
        ('aud', ['qarness-web:console']),
        ('sub', '123'),
        ('sid', None),
        ('jti', None),
        ('typ', 'refresh'),
        ('epoch', True),
        ('iat', '0'),
        ('exp', 0),
    ],
)
def test_invalid_access_claim(tmp_path: Path, field: str, value: object) -> None:
    """서명이 맞아도 필수 클레임과 키 식별자 검증을 빠져나갈 수 없다."""
    settings = make_settings(tmp_path, database='test', instance_id=uuid4())
    codec = JwtCodec(settings)
    now = datetime.now(UTC)
    claims = AccessClaims(uuid4(), uuid4(), 0)
    encoded = codec.encode(claims, now)
    assert codec.decode(encoded) == claims
    assert codec.decode(codec.encode(claims, now - ACCESS_TTL)) is None
    header = jwt.get_unverified_header(encoded)
    payload = jwt.decode(encoded, options={'verify_signature': False})
    if value is None:
        del payload[field]
    else:
        target = header if field == 'kid' else payload
        target[field] = value
    modified = jwt.encode(payload, settings.jwt_signing_key.get_secret_value(), algorithm='HS256', headers=header)
    assert codec.decode(modified) is None


def test_access_algorithm_is_pinned(tmp_path: Path) -> None:
    """같은 키로 유효한 클레임에 HS384 서명을 해도 거절한다."""
    settings = make_settings(tmp_path, database='test', instance_id=uuid4())
    codec = JwtCodec(settings)
    token = codec.encode(AccessClaims(uuid4(), uuid4(), 0), datetime.now(UTC))
    payload = jwt.decode(token, options={'verify_signature': False})
    header = jwt.get_unverified_header(token)
    alternate = jwt.encode(
        payload,
        settings.jwt_signing_key.get_secret_value(),
        algorithm='HS384',
        headers={'kid': header['kid']},
    )
    assert codec.decode(alternate) is None
