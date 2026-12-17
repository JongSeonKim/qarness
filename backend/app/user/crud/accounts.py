from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import DBAPIError, IntegrityError

from backend.app.user.domain.errors import AccountEmailInUseError, AccountLockBusyError
from backend.app.user.model import Account, AccountProject, AccountRole, AgentProfile

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def has_humans(db: AsyncSession) -> bool:
    return bool(await db.scalar(select(select(Account.id).where(Account.kind == 'human').exists())))


async def has_active_admin(db: AsyncSession) -> bool:
    admins = (
        select(Account.id)
        .join(AccountRole)
        .where(Account.kind == 'human', Account.status == 'active', AccountRole.role == 'admin')
    )
    return bool(await db.scalar(select(admins.exists())))


async def insert_human(db: AsyncSession, account: Account, role: AccountRole, profiles: list[AgentProfile]) -> None:
    db.add(account)
    try:
        await db.flush()
    except IntegrityError as exc:
        driver_error = getattr(exc.orig, '__cause__', None)
        if getattr(driver_error, 'constraint_name', None) != 'account_email_norm_key':
            raise
        raise AccountEmailInUseError from None
    db.add(role)
    db.add_all(profiles)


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


async def lock_accounts(db: AsyncSession, ids: list[UUID], *, nowait: bool = False) -> dict[UUID, Account]:
    try:
        rows = await db.scalars(
            select(Account)
            .where(Account.id.in_(ids), Account.kind == 'human')
            .order_by(Account.id)
            .with_for_update(nowait=nowait)
            .execution_options(populate_existing=True)
        )
    except DBAPIError as exc:
        if not nowait or getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        raise AccountLockBusyError from None
    return {account.id: account for account in rows}


def assign_projects(db: AsyncSession, account_id: UUID, project_ids: list[UUID]) -> None:
    db.add_all(AccountProject(account_id=account_id, project_id=project_id) for project_id in project_ids)
