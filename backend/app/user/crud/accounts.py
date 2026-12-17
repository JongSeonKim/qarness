from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.user.model import Account, AccountRole, AgentProfile

if TYPE_CHECKING:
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
    await db.flush()
    db.add(role)
    db.add_all(profiles)
