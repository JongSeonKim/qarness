import secrets

from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.user import model as user_model
from backend.app.user.crud import author_keys as author_keys_crud
from backend.app.user.domain.author_keys import AUTHOR_KEY_PREFIX, AUTHOR_KEY_RANDOM_LENGTH
from backend.app.user.domain.author_keys import Issued as Issued
from backend.app.user.domain.author_keys import KeyStatus as KeyStatus
from backend.app.user.domain.generated_secrets import GENERATION_ALPHABET
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def _active_personal_account(
    db: AsyncSession, owner_id: UUID, *, lock: bool = False
) -> user_model.Account | None:
    account = await author_keys_crud.personal_account(db, owner_id, lock=lock)
    if account is not None and account.status != 'active':
        raise ContractFailureError('AUTHOR_ACCOUNT_DISABLED')
    return account


async def read_status(db: AsyncSession, owner_id: UUID) -> KeyStatus | None:
    account = await _active_personal_account(db, owner_id)
    if account is None:
        return None
    key = await author_keys_crud.current_key(db, account.id)
    return KeyStatus(key.id, key.issued_at) if key is not None else None


async def _personal_account_for_write(db: AsyncSession, owner_id: UUID, *, create: bool = False) -> user_model.Account:
    # The caller holds the human account lock before reading or creating the personal account.
    account = await _active_personal_account(db, owner_id, lock=True)
    if account is None and create:
        return await author_keys_crud.create_personal_account(db, owner_id)
    if account is None:
        raise ContractFailureError('STALE_REVISION')
    return account


def _insert(db: AsyncSession, account_id: UUID, *, now: datetime) -> Issued:
    secret = AUTHOR_KEY_PREFIX + ''.join(secrets.choice(GENERATION_ALPHABET) for _ in range(AUTHOR_KEY_RANDOM_LENGTH))
    key = user_model.AuthorKey(
        id=uuid4(), account_id=account_id, digest=sha256(secret.encode('ascii')).digest(), issued_at=now
    )
    author_keys_crud.insert_key(db, key)
    return Issued(key.id, now, secret)


async def issue(db: AsyncSession, owner_id: UUID, *, now: datetime) -> Issued:
    account = await _personal_account_for_write(db, owner_id, create=True)
    if await author_keys_crud.current_key(db, account.id) is not None:
        raise ContractFailureError('STALE_REVISION')
    return _insert(db, account.id, now=now)


async def _revoke_current(db: AsyncSession, owner_id: UUID, key_id: UUID, *, now: datetime) -> UUID:
    account = await _personal_account_for_write(db, owner_id)
    key = await author_keys_crud.current_key(db, account.id)
    if key is None or key.id != key_id:
        raise ContractFailureError('STALE_REVISION')
    await author_keys_crud.revoke_key(db, key, now=now)
    return account.id


async def revoke(db: AsyncSession, owner_id: UUID, key_id: UUID, *, now: datetime) -> None:
    await _revoke_current(db, owner_id, key_id, now=now)


async def rotate(db: AsyncSession, owner_id: UUID, key_id: UUID, *, now: datetime) -> Issued:
    account_id = await _revoke_current(db, owner_id, key_id, now=now)
    return _insert(db, account_id, now=now)
