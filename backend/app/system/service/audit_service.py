from typing import TYPE_CHECKING, Any

from backend.app.system.model import Audit

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


async def record(
    session: AsyncSession,
    event: str,
    *,
    actor_id: UUID | None = None,
    subject_id: UUID | None = None,
    request_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """감사 행 하나를 같은 트랜잭션에 더한다. 커밋은 호출한 쪽이 한다. 비밀 원문은 넘기지 않는다."""
    session.add(
        Audit(event=event, actor_id=actor_id, subject_id=subject_id, request_id=request_id, details=details or {}),
    )
    await session.flush()
