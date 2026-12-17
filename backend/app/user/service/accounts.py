from typing import TYPE_CHECKING

from backend.app.user.crud import accounts as user_accounts
from backend.app.user.crud.accounts import (
    assign_projects,
)
from backend.app.user.crud.accounts import (
    count_active_admins as count_active_admins,
)
from backend.app.user.crud.accounts import (
    find_human as find_human,
)
from backend.app.user.crud.accounts import (
    is_web_account as is_web_account,
)
from backend.app.user.crud.accounts import (
    list_humans as list_humans,
)
from backend.app.user.crud.accounts import (
    lock_accounts as lock_accounts,
)
from backend.app.user.crud.accounts import project_members as project_members
from backend.app.user.domain.accounts import AccountIdentity as AccountIdentity
from backend.app.user.domain.errors import AccountEmailInUseError as AccountEmailInUseError
from backend.app.user.domain.errors import AccountLockBusyError as AccountLockBusyError
from backend.app.user.domain.errors import LastAdminRequiredError as LastAdminRequiredError
from backend.app.user.service import add_human
from backend.app.user.service.passwords import TEMPORARY_TTL, replace_password

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.user.model import Account
    from backend.database import AsyncSession


type LockedAccounts = dict[UUID, Account]


async def create_temporary_user(
    db: AsyncSession, *, email: str, hashed: str, projects: list[UUID], now: datetime
) -> UUID:
    account_id = await add_human(
        db, email=email, hashed_password=hashed, role='user', temporary_until=now + TEMPORARY_TTL
    )
    assign_projects(db, account_id, projects)
    return account_id


async def reset_temporary(db: AsyncSession, target: Account, *, hashed: str, now: datetime) -> None:
    await replace_password(db, target, hashed=hashed, temporary=True, now=now)


async def replace_project_assignments(db: AsyncSession, account_id: UUID, project_ids: set[UUID]) -> set[UUID]:
    return await user_accounts.replace_project_assignments(db, account_id, project_ids)


async def all_project_assignments(db: AsyncSession) -> dict[UUID, list[UUID]]:
    return await user_accounts.all_project_assignments(db)


async def list_builtin_profile_ids(db: AsyncSession, account_id: UUID) -> list[tuple[UUID, str]]:
    return [(profile.id, profile.kind) for profile in await user_accounts.list_builtin_profiles(db, account_id)]


async def change_human_role(db: AsyncSession, target: Account, role: str) -> bool:
    admin = await user_accounts.has_admin_role(db, target.id)
    if admin == (role == 'admin'):
        return False
    if admin and target.status == 'active' and await user_accounts.count_active_admins(db) == 1:
        raise LastAdminRequiredError
    await user_accounts.replace_human_role(db, target.id, role)
    return True
