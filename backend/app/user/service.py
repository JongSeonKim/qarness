from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from pwdlib import PasswordHash
from sqlalchemy import select

from backend.app.user.domain import (
    ADMIN_PERMISSIONS,
    BUILTIN_ROLES,
    QA_PERMISSIONS,
    normalize_email,
    validate_password,
)
from backend.app.user.domain import PASSWORD_MAX_LENGTH as PASSWORD_MAX_LENGTH
from backend.app.user.model import Account, AccountRole, AgentProfile, Permission, Role, RolePermission

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

password_hash = PasswordHash.recommended()


def prepare_account(email: str, password: str) -> tuple[str, str]:
    normalized = normalize_email(email)
    validate_password(password)
    return normalized, password_hash.hash(password)


async def has_humans(db: AsyncSession) -> bool:
    return bool(await db.scalar(select(select(Account.id).where(Account.kind == 'human').exists())))


async def has_active_admin(db: AsyncSession) -> bool:
    admins = (
        select(Account.id)
        .join(AccountRole)
        .where(Account.kind == 'human', Account.status == 'active', AccountRole.role == 'admin')
    )
    return bool(await db.scalar(select(admins.exists())))


async def has_rbac_seed(db: AsyncSession) -> bool:
    roles = set(await db.scalars(select(Role.code)))
    permissions = set(await db.scalars(select(Permission.code)))
    grants = {(role, code) for role, code in await db.execute(select(RolePermission.role, RolePermission.code))}
    expected_grants = {('admin', code) for code in ADMIN_PERMISSIONS} | {('user', code) for code in QA_PERMISSIONS}
    return roles == BUILTIN_ROLES and permissions == ADMIN_PERMISSIONS and grants == expected_grants


async def add_human(db: AsyncSession, *, email: str, hashed_password: str, role: str) -> UUID:
    account_id = uuid4()
    db.add(Account(id=account_id, email_norm=email, password_hash=hashed_password, kind='human', status='active'))
    await db.flush()
    db.add(AccountRole(account_id=account_id, role=role))
    db.add_all([
        AgentProfile(id=uuid4(), owner_id=account_id, kind='tc_default', name='실행 기본'),
        AgentProfile(id=uuid4(), owner_id=account_id, kind='review_default', name='검토 기본'),
    ])
    return account_id
