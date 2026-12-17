from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import select

from backend.app.user.model import Account, AccountRole, AuthorKey

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def personal_account(db: AsyncSession, owner_id: UUID, *, lock: bool = False) -> Account | None:
    query = select(Account).where(Account.kind == 'author', Account.owner_id == owner_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


async def create_personal_account(db: AsyncSession, owner_id: UUID) -> Account:
    account = Account(id=uuid4(), kind='author', owner_id=owner_id, status='active')
    db.add(account)
    await db.flush()
    db.add(AccountRole(account_id=account.id, role='agent'))
    return account


async def current_key(db: AsyncSession, account_id: UUID) -> AuthorKey | None:
    return await db.scalar(select(AuthorKey).where(AuthorKey.account_id == account_id, AuthorKey.revoked_at.is_(None)))


def insert_key(db: AsyncSession, key: AuthorKey) -> None:
    db.add(key)


async def revoke_key(db: AsyncSession, key: AuthorKey, *, now: datetime) -> None:
    key.revoked_at = now
    # Flush the revocation before a rotation inserts the next active key.
    await db.flush()
