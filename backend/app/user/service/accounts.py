from typing import TYPE_CHECKING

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
from backend.app.user.domain.accounts import AccountIdentity as AccountIdentity
from backend.app.user.domain.errors import AccountEmailInUseError as AccountEmailInUseError
from backend.app.user.domain.errors import AccountLockBusyError as AccountLockBusyError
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
