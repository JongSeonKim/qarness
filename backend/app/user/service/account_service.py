from typing import TYPE_CHECKING

from sqlalchemy import func, select

from backend.app.user.domain.rbac import RoleCode
from backend.app.user.model import Account, AccountRole

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


async def count(session: AsyncSession) -> int:
    """모든 종류의 계정 수."""
    return await session.scalar(select(func.count()).select_from(Account)) or 0


async def create_initial_admin(session: AsyncSession, *, email: str, password_hash: str) -> UUID:
    """설치 행을 잠그고 계정이 0건임을 확인한 트랜잭션에 사람 관리자와 역할을 추가한다."""
    account = Account(kind='human', email_norm=email, password_hash=password_hash)
    session.add(account)
    await session.flush()
    session.add(AccountRole(account_id=account.id, role_code=RoleCode.admin))
    return account.id
