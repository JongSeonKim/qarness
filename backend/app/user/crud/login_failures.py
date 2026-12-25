from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import delete, func, select

from backend.app.user.model import LoginFailure

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


async def lock_failure_keys(db: AsyncSession, keys: set[int]) -> None:
    for identifier in sorted(keys):
        await db.execute(select(func.pg_advisory_xact_lock(identifier)))


async def failure_thresholds(
    db: AsyncSession, *, email_key: str, email_limit: int, ip_key: str, ip_limit: int, cutoff: datetime
) -> list[datetime]:
    thresholds = []
    for column, key, limit in (
        (LoginFailure.email_key, email_key, email_limit),
        (LoginFailure.ip_key, ip_key, ip_limit),
    ):
        threshold = await db.scalar(
            select(LoginFailure.at)
            .where(column == key, LoginFailure.at > cutoff)
            .order_by(LoginFailure.at.desc())
            .offset(limit - 1)
            .limit(1)
        )
        if threshold is not None:
            thresholds.append(threshold)
    return thresholds


async def record_failure(db: AsyncSession, *, email_key: str, ip_key: str, now: datetime, cutoff: datetime) -> UUID:
    await db.execute(delete(LoginFailure).where(LoginFailure.at <= cutoff))
    failure_id = uuid4()
    db.add(LoginFailure(id=failure_id, email_key=email_key, ip_key=ip_key, at=now))
    return failure_id


async def delete_failure(db: AsyncSession, failure_id: UUID) -> None:
    await db.execute(delete(LoginFailure).where(LoginFailure.id == failure_id))
