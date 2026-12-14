"""초대 토큰과 S13 상태 계산."""

from enum import StrEnum
from hashlib import sha256
from secrets import token_urlsafe
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


class InviteState(StrEnum):
    valid = 'valid'
    expired = 'expired'
    used = 'used'
    cancelled = 'cancelled'


def invite_state(
    now: datetime, expires_at: datetime, consumed_at: datetime | None, revoked_at: datetime | None
) -> InviteState:
    if revoked_at is not None:
        return InviteState.cancelled
    if consumed_at is not None:
        return InviteState.used
    return InviteState.expired if now >= expires_at else InviteState.valid


def new_invite_token() -> str:
    return 'qwi_' + token_urlsafe(32)


def token_digest(token: str) -> bytes:
    return sha256(token.encode()).digest()
