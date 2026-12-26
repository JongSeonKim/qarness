from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from backend.app.user import model as user_model
from backend.app.user.crud import accounts as accounts_crud
from backend.app.user.crud import rbac as rbac_crud
from backend.app.user.domain import (
    ADMIN_PERMISSIONS,
    BUILTIN_ROLES,
    QA_PERMISSIONS,
    normalize_email,
    validate_password,
)

if TYPE_CHECKING:
    from datetime import datetime

    from backend.database import AsyncSession
    from backend.database.query import Predicate

# OWASP minimum for Argon2id (memory in KiB): 64MiB per hash made the 256MB server swap and stall.
password_hash = PasswordHash((Argon2Hasher(memory_cost=19456, time_cost=2, parallelism=1),))


def prepare_account(email: str, password: str) -> tuple[str, str]:
    normalized = normalize_email(email)
    validate_password(password)
    return normalized, password_hash.hash(password)


def normalize_human_email(email: str) -> str:
    return normalize_email(email)


def validate_human_password(password: str) -> str:
    validate_password(password)
    return password


async def has_humans(db: AsyncSession) -> bool:
    return await accounts_crud.has_humans(db)


async def has_active_admin(db: AsyncSession) -> bool:
    return await accounts_crud.has_active_admin(db)


def active_admin_exists() -> Predicate:
    """Supply the same administrator check for the entry gate's combined read."""
    return accounts_crud.active_admin_exists()


async def has_rbac_seed(db: AsyncSession) -> bool:
    roles, permissions, grants = await rbac_crud.read_seed_grants(db)
    expected_grants = {('admin', code) for code in ADMIN_PERMISSIONS} | {('user', code) for code in QA_PERMISSIONS}
    return roles == BUILTIN_ROLES and permissions == ADMIN_PERMISSIONS and grants == expected_grants


async def add_human(
    db: AsyncSession, *, email: str, hashed_password: str, role: str, temporary_until: datetime | None = None
) -> UUID:
    account_id = uuid4()
    await accounts_crud.insert_human(
        db,
        user_model.Account(
            id=account_id,
            email_norm=email,
            password_hash=hashed_password,
            kind='human',
            status='active',
            must_change_password=temporary_until is not None,
            temporary_password_expires_at=temporary_until,
        ),
        user_model.AccountRole(account_id=account_id, role=role),
        [
            user_model.AgentProfile(id=uuid4(), owner_id=account_id, kind='tc_default', name='TC 실행 기본'),
            user_model.AgentProfile(id=uuid4(), owner_id=account_id, kind='review_default', name='AI 검토 기본'),
        ],
        user_model.DaemonOwner(owner_id=account_id),
    )
    return account_id
