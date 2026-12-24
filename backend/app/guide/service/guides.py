from typing import TYPE_CHECKING

from backend.app.guide.crud import guides as guides_crud
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def latest_guide(db: AsyncSession, role: str) -> tuple[int, str] | None:
    guide = await guides_crud.latest_guide(db, role)
    return (guide.revision, guide.body) if guide is not None else None


async def evidence_rule(db: AsyncSession) -> tuple[int, str]:
    """The revision and body of the evidence criteria in force: the highest revision."""
    rule = await guides_crud.latest_evidence_rule(db)
    if rule is None:
        raise ContractFailureError('UNAVAILABLE')
    return rule.revision, rule.body
