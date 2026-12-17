from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.guide.model import EvidenceRule, Guide

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def guides_at_revision(db: AsyncSession, revision: int) -> list[Guide]:
    return list(await db.scalars(select(Guide).where(Guide.revision == revision)))


async def evidence_rule_at_revision(db: AsyncSession, revision: int) -> EvidenceRule | None:
    return await db.get(EvidenceRule, revision)
