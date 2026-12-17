from hashlib import sha256
from typing import TYPE_CHECKING

from backend.app.guide.crud.guides import evidence_rule_at_revision, guides_at_revision

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def has_guide_seed(db: AsyncSession) -> bool:
    guides = {
        guide.role
        for guide in await guides_at_revision(db, 1)
        if guide.body and guide.body_hash == sha256(guide.body.encode()).hexdigest()
    }
    evidence = await evidence_rule_at_revision(db, 1)
    return (
        {'execution', 'review', 'author'} <= guides
        and evidence is not None
        and bool(evidence.body)
        and evidence.body_hash == sha256(evidence.body.encode()).hexdigest()
    )
