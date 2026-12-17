import math
import secrets

from datetime import timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import uuid4

from anyio import CapacityLimiter, to_thread
from sqlalchemy import delete, func, select

from backend.app.user.model import LoginFailure
from backend.app.user.service import password_hash
from backend.app.user.service.sessions import end_sessions

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from backend.app.user.model import Account

TEMPORARY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_'
TEMPORARY_TTL = timedelta(hours=24)
_FAILURE_WINDOW = timedelta(minutes=10)
# Use the same Argon2 path for unknown emails and passwords that cannot authenticate.
_DUMMY_HASH = password_hash.hash(secrets.token_urlsafe(32))
_hash_slots = CapacityLimiter(4)


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(password_hash.hash, password, limiter=_hash_slots)


async def verify_password(password: str, encoded: str | None) -> bool:
    matches = await to_thread.run_sync(password_hash.verify, password, encoded or _DUMMY_HASH, limiter=_hash_slots)
    return encoded is not None and matches


async def new_temporary() -> tuple[str, str]:
    value = ''.join(secrets.choice(TEMPORARY_ALPHABET) for _ in range(16))
    return value, await hash_password(value)


async def replace_password(db: AsyncSession, account: Account, *, hashed: str, temporary: bool, now: datetime) -> None:
    account.password_hash = hashed
    account.must_change_password = temporary
    account.temporary_password_expires_at = now + TEMPORARY_TTL if temporary else None
    account.temporary_password_used_at = None
    await end_sessions(db, account, now=now)


class FailureLimit:
    def __init__(self, email: str, ip: str) -> None:
        self.email_key = sha256(f'qarness-email:{email}'.encode()).hexdigest()
        self.ip_key = sha256(f'qarness-ip:{ip}'.encode()).hexdigest()

    async def lock(self, db: AsyncSession) -> None:
        ids = {int.from_bytes(bytes.fromhex(key[:16]), signed=True) for key in (self.email_key, self.ip_key)}
        for identifier in sorted(ids):
            await db.execute(select(func.pg_advisory_xact_lock(identifier)))

    async def retry_after(self, db: AsyncSession, *, now: datetime) -> int:
        cutoff = now - _FAILURE_WINDOW
        unlock_at = now
        for column, key, limit in ((LoginFailure.email_key, self.email_key, 5), (LoginFailure.ip_key, self.ip_key, 30)):
            threshold_hit = await db.scalar(
                select(LoginFailure.at)
                .where(column == key, LoginFailure.at > cutoff)
                .order_by(LoginFailure.at.desc())
                .offset(limit - 1)
                .limit(1)
            )
            if threshold_hit is not None:
                unlock_at = max(unlock_at, threshold_hit + _FAILURE_WINDOW)
        return math.ceil((unlock_at - now).total_seconds())

    async def record(self, db: AsyncSession, *, now: datetime) -> None:
        await db.execute(delete(LoginFailure).where(LoginFailure.at <= now - _FAILURE_WINDOW))
        db.add(LoginFailure(id=uuid4(), email_key=self.email_key, ip_key=self.ip_key, at=now))
