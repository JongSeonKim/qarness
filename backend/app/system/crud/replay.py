from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.system.model import RequestItem, RequestReplay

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


async def keyed_result(db: AsyncSession, owner_id: UUID, digest: bytes) -> RequestReplay | None:
    """A stored answer that belongs to neither a proposal nor a round."""
    return await db.scalar(
        select(RequestReplay).where(
            RequestReplay.owner_id == owner_id,
            RequestReplay.key_digest == digest,
            RequestReplay.proposal_id.is_(None),
            RequestReplay.round_id.is_(None),
        )
    )


def save(db: AsyncSession, row: RequestReplay) -> None:
    db.add(row)


async def item_keys_used(db: AsyncSession, owner_id: UUID, operation: str, item_keys: list[UUID]) -> bool:
    found = await db.scalar(
        select(RequestItem.id)
        .where(
            RequestItem.owner_id == owner_id,
            RequestItem.operation == operation,
            RequestItem.item_key.in_(item_keys),
        )
        .limit(1)
    )
    return found is not None


async def insert_items(db: AsyncSession, rows: list[RequestItem]) -> None:
    db.add_all(rows)
    await db.flush()


async def items(db: AsyncSession, owner_id: UUID, operation: str, digest: bytes) -> list[RequestItem]:
    return list(
        await db.scalars(
            select(RequestItem)
            .where(
                RequestItem.owner_id == owner_id, RequestItem.operation == operation, RequestItem.key_digest == digest
            )
            .order_by(RequestItem.position)
        )
    )


async def read_item(db: AsyncSession, item_id: UUID) -> RequestItem:
    return (await db.scalars(select(RequestItem).where(RequestItem.id == item_id))).one()
