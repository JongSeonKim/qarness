import math
import secrets

from datetime import timedelta
from hashlib import sha256
from typing import TYPE_CHECKING

from anyio import CapacityLimiter, to_thread

from backend.app.user.crud import accounts as accounts_crud
from backend.app.user.crud import login_failures as login_failures_crud
from backend.app.user.domain import validate_password
from backend.app.user.domain.generated_secrets import GENERATION_ALPHABET
from backend.app.user.service import accounts, password_hash, sessions

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.user.domain.accounts import AccountState
    from backend.database import AsyncSession

TEMPORARY_ALPHABET = GENERATION_ALPHABET
TEMPORARY_TTL = timedelta(hours=24)
_FAILURE_WINDOW = timedelta(minutes=10)
# Use the same Argon2 path for unknown emails and passwords that cannot authenticate.
_DUMMY_HASH = password_hash.hash(secrets.token_urlsafe(32))
# One slot caps concurrent password hashing at one Argon2 allocation.
_hash_slots = CapacityLimiter(1)


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(password_hash.hash, password, limiter=_hash_slots)


async def verify_password(password: str, encoded: str | None) -> bool:
    matches = await to_thread.run_sync(password_hash.verify, password, encoded or _DUMMY_HASH, limiter=_hash_slots)
    return encoded is not None and matches


def login_hash(account: AccountState | None) -> str | None:
    """The hash a login may match, or None when no password can open the account."""
    if account is None or account.status != 'active' or account.temporary_password_used_at is not None:
        return None
    return account.password_hash


async def new_temporary() -> tuple[str, str]:
    while True:
        value = ''.join(secrets.choice(TEMPORARY_ALPHABET) for _ in range(16))
        try:
            validate_password(value)
        except ValueError:
            continue
        return value, await hash_password(value)


async def replace_password(
    db: AsyncSession, account_id: UUID, *, hashed: str, temporary: bool, now: datetime
) -> AccountState:
    account = await accounts_crud.read_account(db, account_id)
    account.password_hash = hashed
    account.must_change_password = temporary
    account.temporary_password_expires_at = now + TEMPORARY_TTL if temporary else None
    account.temporary_password_used_at = None
    await sessions.end_sessions(db, account_id, now=now)
    return accounts.account_state(account)


class FailureLimit:
    def __init__(self, email: str, ip: str) -> None:
        self.email_key = sha256(f'qarness-email:{email}'.encode()).hexdigest()
        self.ip_key = sha256(f'qarness-ip:{ip}'.encode()).hexdigest()

    async def lock(self, db: AsyncSession) -> None:
        ids = {int.from_bytes(bytes.fromhex(key[:16]), signed=True) for key in (self.email_key, self.ip_key)}
        await login_failures_crud.lock_failure_keys(db, ids)

    async def retry_after(self, db: AsyncSession, *, now: datetime) -> int:
        thresholds = await login_failures_crud.failure_thresholds(
            db,
            email_key=self.email_key,
            email_limit=5,
            ip_key=self.ip_key,
            ip_limit=30,
            cutoff=now - _FAILURE_WINDOW,
        )
        unlock_at = max((threshold + _FAILURE_WINDOW for threshold in thresholds), default=now)
        return math.ceil((unlock_at - now).total_seconds())

    async def reserve(self, db: AsyncSession, *, now: datetime) -> UUID:
        """Count this attempt as a failure before its password is checked, under the lock that found room for it.

        The row stays when the attempt fails or never finishes. ``release`` takes it back.
        """
        return await login_failures_crud.record_failure(
            db,
            email_key=self.email_key,
            ip_key=self.ip_key,
            now=now,
            cutoff=now - _FAILURE_WINDOW,
        )

    @staticmethod
    async def release(db: AsyncSession, reservation: UUID) -> None:
        await login_failures_crud.delete_failure(db, reservation)
