"""콘솔 접근 JWT의 발급과 검증."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import jwt

from backend.core.conf import MIN_JWT_KEY_BYTES

if TYPE_CHECKING:
    from backend.core.conf import Settings

ACCESS_TTL = timedelta(minutes=15)
_ALGORITHM = 'HS256'
_REQUIRED = ['iss', 'aud', 'typ', 'sub', 'sid', 'jti', 'epoch', 'iat', 'exp']
_MAX_TOKEN_LENGTH = 4096


@dataclass(frozen=True, slots=True)
class AccessClaims:
    account_id: UUID
    session_id: UUID
    epoch: int


def _canonical_uuid(value: object) -> UUID:
    if not isinstance(value, str):
        raise TypeError
    identifier = UUID(value)
    if str(identifier) != value:
        raise ValueError
    return identifier


class JwtCodec:
    def __init__(self, settings: Settings) -> None:
        self._key = settings.jwt_signing_key.get_secret_value().encode()
        if len(self._key) < MIN_JWT_KEY_BYTES:
            raise ValueError('JWT 서명 키가 너무 짧습니다')
        self._kid = sha256(b'qarness-web-jwt-kid:' + self._key).hexdigest()[:12]
        self._issuer = settings.jwt_issuer
        self._audience = settings.jwt_audience

    def encode(self, claims: AccessClaims, issued_at: datetime) -> str:
        return jwt.encode(
            {
                'iss': self._issuer,
                'aud': self._audience,
                'typ': 'access',
                'sub': str(claims.account_id),
                'sid': str(claims.session_id),
                'jti': str(uuid4()),
                'epoch': claims.epoch,
                'iat': issued_at,
                'exp': issued_at + ACCESS_TTL,
            },
            self._key,
            algorithm=_ALGORITHM,
            headers={'kid': self._kid},
        )

    def decode(self, token: str | None) -> AccessClaims | None:
        if not token or len(token) > _MAX_TOKEN_LENGTH:
            return None
        try:
            if jwt.get_unverified_header(token).get('kid') != self._kid:
                return None
            payload = jwt.decode(
                token,
                self._key,
                algorithms=[_ALGORITHM],
                issuer=self._issuer,
                audience=self._audience,
                leeway=0,
                options={'require': _REQUIRED, 'strict_aud': True, 'enforce_minimum_key_length': True},
            )
            if payload['typ'] != 'access' or any(type(payload[name]) is not int for name in ('epoch', 'iat', 'exp')):
                return None
            if payload['epoch'] < 0 or not 0 < payload['exp'] - payload['iat'] <= ACCESS_TTL.total_seconds():
                return None
            if _canonical_uuid(payload['jti']).version != 4:
                return None
            return AccessClaims(_canonical_uuid(payload['sub']), _canonical_uuid(payload['sid']), payload['epoch'])
        except jwt.InvalidTokenError, ValueError, TypeError, OverflowError:
            return None


def has_legacy_claims(token: str | None) -> bool:
    """서명이 없는 클레임 검사는 거절된 요청의 감사 여부에만 사용한다."""
    if not token or len(token) > _MAX_TOKEN_LENGTH:
        return False
    try:
        payload = jwt.decode(token, options={'verify_signature': False})
    except jwt.InvalidTokenError:
        return False
    issuer = payload.get('iss')
    return (isinstance(issuer, str) and issuer.startswith('qarness:')) or payload.get('aud') == 'qarness:console'
