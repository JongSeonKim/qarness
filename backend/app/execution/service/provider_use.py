"""Whether unfinished runs still need one of a person's providers."""

from typing import TYPE_CHECKING

from backend.app.execution.crud import runs as runs_crud

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def provider_in_use(db: AsyncSession, owner_id: UUID, provider: str, *, review_scheduled: bool) -> bool:
    """A run that has not ended needs the provider it executes with.

    With ``review_scheduled`` it also needs the provider of the review that follows it. A request item that is still
    pending is not a run and holds nothing: it reads the switch again, under the owner lock, when it is processed.
    """
    roles = ('tc', 'review') if review_scheduled else ('tc',)
    return await runs_crud.unfinished_uses(db, owner_id, provider, roles)
