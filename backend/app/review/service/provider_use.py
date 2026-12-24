"""Whether unfinished or scheduled reviews still need one of a person's providers."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def provider_in_use(db: AsyncSession, owner_id: UUID, provider: str) -> bool:  # ruff:ignore[unused-async]
    """No review is queued, scheduled or running yet, so none can hold a provider."""
    return False
