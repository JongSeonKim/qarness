from hashlib import sha256
from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.guide.model import EvidenceRule, Guide

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def has_guide_seed(db: AsyncSession) -> bool:
    guides = {
        guide.role
        for guide in await db.scalars(select(Guide).where(Guide.revision == 1))
        if guide.body and guide.body_hash == sha256(guide.body.encode()).hexdigest()
    }
    evidence = await db.get(EvidenceRule, 1)
    return (
        {'execution', 'review', 'author'} <= guides
        and evidence is not None
        and bool(evidence.body)
        and evidence.body_hash == sha256(evidence.body.encode()).hexdigest()
    )
