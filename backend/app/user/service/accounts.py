from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on

from backend.app.user.model import Account, AccountProject, AccountRole
from backend.app.user.service import add_human
from backend.app.user.service.passwords import TEMPORARY_TTL, replace_password

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


type LockedAccounts = dict[UUID, Account]


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    id: UUID
    email: str
    epoch: int


async def find_human(db: AsyncSession, email: str, *, lock: bool = False) -> Account | None:
    query = select(Account).where(Account.kind == 'human', Account.email_norm == email)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


async def list_humans(db: AsyncSession) -> list[tuple[Account, str]]:
    rows = await db.execute(
        select(Account, AccountRole.role)
        .join(AccountRole, AccountRole.account_id == Account.id)
        .where(Account.kind == 'human', AccountRole.role.in_(('admin', 'user')))
        .order_by(Account.email_norm, AccountRole.role, Account.id)
        .ext(distinct_on(Account.email_norm))
    )
    return [(account, role) for account, role in rows]


async def create_temporary_user(
    db: AsyncSession, *, email: str, hashed: str, projects: list[UUID], now: datetime
) -> UUID:
    account_id = await add_human(
        db, email=email, hashed_password=hashed, role='user', temporary_until=now + TEMPORARY_TTL
    )
    db.add_all(AccountProject(account_id=account_id, project_id=project_id) for project_id in projects)
    return account_id


async def lock_accounts(db: AsyncSession, ids: list[UUID], *, nowait: bool = False) -> LockedAccounts:
    rows = await db.scalars(
        select(Account)
        .where(Account.id.in_(ids), Account.kind == 'human')
        .order_by(Account.id)
        .with_for_update(nowait=nowait)
        .execution_options(populate_existing=True)
    )
    return {account.id: account for account in rows}


async def reset_temporary(db: AsyncSession, target: Account, *, hashed: str, now: datetime) -> None:
    await replace_password(db, target, hashed=hashed, temporary=True, now=now)


async def count_active_admins(db: AsyncSession) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(Account)
        .join(AccountRole)
        .where(Account.kind == 'human', Account.status == 'active', AccountRole.role == 'admin')
    )
    return count or 0


async def is_web_account(db: AsyncSession, account_id: UUID) -> bool:
    roles = select(AccountRole.account_id).where(
        AccountRole.account_id == account_id, AccountRole.role.in_(('admin', 'user'))
    )
    return bool(await db.scalar(select(roles.exists())))
