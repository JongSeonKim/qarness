from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from pwdlib import PasswordHash

from backend.app.user.crud import accounts, rbac
from backend.app.user.domain import (
    ADMIN_PERMISSIONS,
    BUILTIN_ROLES,
    QA_PERMISSIONS,
    normalize_email,
    validate_password,
)
from backend.app.user.model import Account, AccountRole, AgentProfile

if TYPE_CHECKING:
    from backend.database import AsyncSession

password_hash = PasswordHash.recommended()


def prepare_account(email: str, password: str) -> tuple[str, str]:
    normalized = normalize_email(email)
    validate_password(password)
    return normalized, password_hash.hash(password)


async def has_humans(db: AsyncSession) -> bool:
    return await accounts.has_humans(db)


async def has_active_admin(db: AsyncSession) -> bool:
    return await accounts.has_active_admin(db)


async def has_rbac_seed(db: AsyncSession) -> bool:
    roles, permissions, grants = await rbac.read_seed_grants(db)
    expected_grants = {('admin', code) for code in ADMIN_PERMISSIONS} | {('user', code) for code in QA_PERMISSIONS}
    return roles == BUILTIN_ROLES and permissions == ADMIN_PERMISSIONS and grants == expected_grants


async def add_human(db: AsyncSession, *, email: str, hashed_password: str, role: str) -> UUID:
    account_id = uuid4()
    await accounts.insert_human(
        db,
        Account(id=account_id, email_norm=email, password_hash=hashed_password, kind='human', status='active'),
        AccountRole(account_id=account_id, role=role),
        [
            AgentProfile(id=uuid4(), owner_id=account_id, kind='tc_default', name='실행 기본'),
            AgentProfile(id=uuid4(), owner_id=account_id, kind='review_default', name='검토 기본'),
        ],
    )
    return account_id
