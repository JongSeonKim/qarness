from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def provider_in_use(db: AsyncSession, owner_id: UUID, provider: str) -> bool:  # ruff:ignore[unused-async]
    # No review can hold a provider until reviews are queued or dispatched.
    return False
