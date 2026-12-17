from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, cast, func, select

from backend.app.proposal.model import Proposal, RequestReplay

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def lock_attachment_candidates(db: AsyncSession, project_id: UUID) -> None:
    # Finalization must take the shared form of this transaction lock before selecting candidates.
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f'proposal-attachments:{project_id}', 0))))


async def next_proposal_key(db: AsyncSession, project_id: UUID) -> str:
    latest = await db.scalar(
        select(func.max(cast(func.substr(Proposal.proposal_key, 3), BigInteger))).where(
            Proposal.project_id == project_id
        )
    )
    return f'P-{(latest or 0) + 1}'


async def find_replay(db: AsyncSession, owner_id: UUID, operation: str, key_digest: bytes) -> RequestReplay | None:
    return await db.get(RequestReplay, (owner_id, operation, key_digest))


async def insert_submission(db: AsyncSession, proposal: Proposal, replay: RequestReplay) -> None:
    db.add(proposal)
    await db.flush()
    db.add(replay)
