from typing import TYPE_CHECKING

from sqlalchemy import func, select

from backend.app.user.model import Account

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def count(session: AsyncSession) -> int:
    """모든 종류의 계정 수."""
    return await session.scalar(select(func.count()).select_from(Account)) or 0
