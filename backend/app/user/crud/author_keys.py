from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import aliased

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
    account = Account(id=uuid4(), kind='author', owner_id=owner_id)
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
    # Flush before inserting the replacement because the unique index allows one active key per account.
    await db.flush()


async def revoke_unrevoked_keys(db: AsyncSession, account_id: UUID, *, now: datetime) -> None:
    keys = await db.scalars(
        select(AuthorKey)
        .where(AuthorKey.account_id == account_id, AuthorKey.revoked_at.is_(None))
        .order_by(AuthorKey.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for key in keys:
        key.revoked_at = now
    await db.flush()


async def find_key_identity(
    db: AsyncSession, *, digest: bytes | None = None, key_id: UUID | None = None
) -> tuple[UUID, UUID, UUID, str] | None:
    owner = aliased(Account)
    query = (
        select(owner.id, Account.id, AuthorKey.id, AccountRole.role)
        .select_from(AuthorKey)
        .join(Account, Account.id == AuthorKey.account_id)
        .join(owner, owner.id == Account.owner_id)
        .join(AccountRole, AccountRole.account_id == owner.id)
        .where(
            Account.kind == 'author',
            owner.kind == 'human',
            owner.status == 'active',
            AccountRole.role.in_(('admin', 'user')),
            AuthorKey.revoked_at.is_(None),
        )
        .order_by(AccountRole.role)
        .limit(1)
    )
    query = query.where(AuthorKey.id == key_id) if key_id is not None else query.where(AuthorKey.digest == digest)
    row = (await db.execute(query)).first()
    return (row[0], row[1], row[2], row[3]) if row is not None else None
