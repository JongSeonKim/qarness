from typing import TYPE_CHECKING

from backend.app.release.crud import checks as checks_crud
from backend.app.release.domain.checks import TARGETS as TARGETS
from backend.app.release.domain.checks import Coverage as Coverage
from backend.app.release.domain.checks import RejectionKind as RejectionKind
from backend.app.release.domain.checks import (
    RejectionRecord as RejectionRecord,  # ruff:ignore[typing-only-first-party-import]
)
from backend.app.release.domain.checks import assess_coverage as assess_coverage

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def record_rejection(db: AsyncSession, row: RejectionRecord) -> bool:
    return await checks_crud.insert_rejection(db, row)
