from typing import TYPE_CHECKING

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import DBAPIError, IntegrityError

from backend.app.user.domain.errors import AccountEmailInUseError, AccountLockBusyError
from backend.app.user.model import (
    Account,
    AccountPermission,
    AccountProject,
    AccountRole,
    AgentProfile,
    DaemonOwner,
    RolePermission,
)

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession
    from backend.database.query import Predicate


async def has_humans(db: AsyncSession) -> bool:
    return bool(await db.scalar(select(select(Account.id).where(Account.kind == 'human').exists())))


def active_admin_exists() -> Predicate:
    admins = (
        select(Account.id)
        .join(AccountRole)
        .where(Account.kind == 'human', Account.status == 'active', AccountRole.role == 'admin')
    )
    return admins.exists()


async def has_active_admin(db: AsyncSession) -> bool:
    return bool(await db.scalar(select(active_admin_exists())))


async def insert_human(
    db: AsyncSession,
    account: Account,
    role: AccountRole,
    profiles: list[AgentProfile],
    daemon_owner: DaemonOwner,
) -> None:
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
    db.add(daemon_owner)
    await db.flush()


async def find_human(db: AsyncSession, email: str, *, lock: bool = False) -> Account | None:
    query = select(Account).where(Account.kind == 'human', Account.email_norm == email)
    if lock:
        query = query.with_for_update(key_share=True).execution_options(populate_existing=True)
    return await db.scalar(query)


async def find_human_role(db: AsyncSession, account_id: UUID) -> str | None:
    return await db.scalar(
        select(AccountRole.role)
        .where(
            AccountRole.account_id == account_id,
            AccountRole.role.in_(('admin', 'user')),
        )
        .order_by(AccountRole.role)
        .limit(1)
    )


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
            .with_for_update(nowait=nowait, key_share=True)
            .execution_options(populate_existing=True)
        )
    except DBAPIError as exc:
        if not nowait or getattr(exc.orig, 'sqlstate', None) != '55P03':
            raise
        raise AccountLockBusyError from None
    return {account.id: account for account in rows}


def assign_projects(db: AsyncSession, account_id: UUID, project_ids: list[UUID]) -> None:
    db.add_all(AccountProject(account_id=account_id, project_id=project_id) for project_id in project_ids)


async def project_members(db: AsyncSession, project_id: UUID) -> list[Account]:
    return list(
        await db.scalars(
            select(Account)
            .join(AccountProject, AccountProject.account_id == Account.id)
            .join(AccountRole, AccountRole.account_id == Account.id)
            .where(Account.kind == 'human', AccountRole.role == 'user', AccountProject.project_id == project_id)
            .order_by(Account.id)
        )
    )


async def replace_project_assignments(db: AsyncSession, account_id: UUID, project_ids: set[UUID]) -> set[UUID]:
    current = set(await db.scalars(select(AccountProject.project_id).where(AccountProject.account_id == account_id)))
    removed = current - project_ids
    if removed:
        await db.execute(
            delete(AccountProject).where(
                AccountProject.account_id == account_id, AccountProject.project_id.in_(removed)
            )
        )
    assign_projects(db, account_id, sorted(project_ids - current))
    return current ^ project_ids


async def all_project_assignments(db: AsyncSession) -> dict[UUID, list[UUID]]:
    result: dict[UUID, list[UUID]] = {}
    for account_id, project_id in await db.execute(
        select(AccountProject.account_id, AccountProject.project_id).order_by(AccountProject.project_id)
    ):
        result.setdefault(account_id, []).append(project_id)
    return result


async def list_live_profiles(db: AsyncSession, account_id: UUID) -> list[AgentProfile]:
    """The execution default, the review default, then the added profiles by name."""
    rank = case((AgentProfile.kind == 'tc_default', 0), (AgentProfile.kind == 'review_default', 1), else_=2)
    return list(
        await db.scalars(
            select(AgentProfile)
            .where(AgentProfile.owner_id == account_id, AgentProfile.archived_at.is_(None))
            .order_by(rank, AgentProfile.name_key, AgentProfile.id)
        )
    )


async def find_live_profile(
    db: AsyncSession, account_id: UUID, profile_id: UUID, *, lock: bool = False
) -> AgentProfile | None:
    query = select(AgentProfile).where(
        AgentProfile.id == profile_id, AgentProfile.owner_id == account_id, AgentProfile.archived_at.is_(None)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(query)


async def lock_builtin_profiles(db: AsyncSession, account_id: UUID) -> list[AgentProfile]:
    return list(
        await db.scalars(
            select(AgentProfile)
            .where(AgentProfile.owner_id == account_id, AgentProfile.kind != 'custom')
            .order_by(AgentProfile.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


async def custom_name_owner(db: AsyncSession, account_id: UUID, name_key: str) -> UUID | None:
    return await db.scalar(
        select(AgentProfile.id).where(
            AgentProfile.owner_id == account_id,
            AgentProfile.kind == 'custom',
            AgentProfile.name_key == name_key,
            AgentProfile.archived_at.is_(None),
        )
    )


def insert_profile(db: AsyncSession, profile: AgentProfile) -> None:
    db.add(profile)


async def has_admin_role(db: AsyncSession, account_id: UUID) -> bool:
    return bool(
        await db.scalar(
            select(
                select(AccountRole.account_id)
                .where(AccountRole.account_id == account_id, AccountRole.role == 'admin')
                .exists()
            )
        )
    )


async def replace_human_role(db: AsyncSession, account_id: UUID, role: str) -> None:
    await db.execute(delete(AccountRole).where(AccountRole.account_id == account_id))
    db.add(AccountRole(account_id=account_id, role=role))


async def read_account(db: AsyncSession, account_id: UUID) -> Account:
    return await db.get_one(Account, account_id)


async def read_account_email(db: AsyncSession, account_id: UUID) -> str | None:
    return await db.scalar(select(Account.email_norm).where(Account.id == account_id))


async def read_account_emails(db: AsyncSession, account_ids: list[UUID]) -> dict[UUID, str]:
    rows = await db.execute(
        select(Account.id, Account.email_norm).where(Account.id.in_(account_ids), Account.email_norm.is_not(None))
    )
    return {account_id: email for account_id, email in rows if email is not None}


async def eligible_readers(db: AsyncSession, project_id: UUID, code: str = 'console.qa.read') -> dict[UUID, str]:
    inherited = (
        select(RolePermission.code).where(RolePermission.role == AccountRole.role, RolePermission.code == code).exists()
    )
    assigned = (
        select(AccountProject.account_id)
        .where(AccountProject.account_id == Account.id, AccountProject.project_id == project_id)
        .exists()
    )
    rows = await db.execute(
        select(Account.id, Account.email_norm)
        .join(AccountRole, AccountRole.account_id == Account.id)
        .outerjoin(AccountPermission, (AccountPermission.account_id == Account.id) & (AccountPermission.code == code))
        .where(
            Account.kind == 'human',
            Account.status == 'active',
            (AccountRole.role == 'admin') | ((AccountRole.role == 'user') & assigned),
            (AccountPermission.effect == 'allow') | (AccountPermission.effect.is_(None) & inherited),
        )
        .order_by(Account.id)
    )
    return {key: email for key, email in rows if email is not None}
