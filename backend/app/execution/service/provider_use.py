from typing import TYPE_CHECKING

from backend.app.execution.crud import runs as runs_crud

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def provider_in_use(db: AsyncSession, owner_id: UUID, provider: str, *, review_scheduled: bool) -> bool:
    # Pending items need no reservation. They recheck the provider switch under the owner lock at acceptance.
    roles = ('tc', 'review') if review_scheduled else ('tc',)
    return await runs_crud.unfinished_uses(db, owner_id, provider, roles)
