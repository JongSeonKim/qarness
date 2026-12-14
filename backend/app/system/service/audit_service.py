from datetime import timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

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


async def record_legacy_credential_rejected(session: AsyncSession, source: str) -> None:
    """요청 출처별로 직렬화해 여러 API 프로세스에서도 1분에 최대 한 건만 쓴다."""
    event = 'auth.legacy_credential_rejected'
    digest = sha256(source.encode()).digest()
    source_id = digest.hex()
    lock_id = int.from_bytes(digest[:8], signed=True)
    await session.execute(select(func.pg_advisory_xact_lock(lock_id)))
    recent = (
        select(Audit.id)
        .where(
            Audit.event == event,
            Audit.details['source'].astext == source_id,
            Audit.at > func.statement_timestamp() - timedelta(minutes=1),
        )
        .exists()
    )
    if not await session.scalar(select(recent)):
        session.add(Audit(event=event, details={'source': source_id}, at=func.clock_timestamp()))
