from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.system.model import RequestReplay

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def proposal(db: AsyncSession, owner_id: UUID, operation: str, digest: bytes) -> RequestReplay | None:
    return await db.get(RequestReplay, (owner_id, operation, digest))


async def round_result(db: AsyncSession, owner_id: UUID, digest: bytes) -> RequestReplay | None:
    return await db.scalar(
        select(RequestReplay).where(
            RequestReplay.owner_id == owner_id, RequestReplay.key_digest == digest, RequestReplay.round_id.is_not(None)
        )
    )


def save(db: AsyncSession, row: RequestReplay) -> None:
    db.add(row)
