from typing import TYPE_CHECKING

from backend.app.guide.crud import guides as guides_crud

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def latest_guide(db: AsyncSession, role: str) -> tuple[int, str] | None:
    guide = await guides_crud.latest_guide(db, role)
    return (guide.revision, guide.body) if guide is not None else None
