from typing import TYPE_CHECKING

from sqlalchemy import and_, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from backend.app.system.domain.audit import AuditEvent
from backend.app.system.model import Audit
from backend.database.errors import DatabaseOperationError

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.app.system.domain.audit import AuditFilter, AuditPosition
    from backend.database import AsyncSession


async def has_admin_creation(db: AsyncSession) -> bool:
    creation = select(Audit.id).where(Audit.event == 'first_admin_created', Audit.outcome == 'success')
    return bool(await db.scalar(select(creation.exists())))


def insert_event(db: AsyncSession, audit: Audit) -> None:
    db.add(audit)


async def list_audit(
    db: AsyncSession,
    filters: AuditFilter,
    *,
    lower_bound: datetime | None,
    upper_bound: datetime,
    after: AuditPosition | None,
    limit: int,
) -> list[Audit]:
    query = select(Audit).where(Audit.event.in_(list(AuditEvent)), Audit.at < upper_bound)
    if lower_bound is not None:
        query = query.where(Audit.at >= lower_bound)
    for column, value in (
        (Audit.event, filters.event),
        (Audit.request_id, filters.request_id),
        (Audit.outcome, filters.outcome),
        (Audit.project_id, filters.project_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if filters.user_id is not None:
        query = query.where(
            or_(
                Audit.actor_id == filters.user_id,
                and_(Audit.subject_type == 'user', Audit.subject_id == filters.user_id),
            )
        )
    if after is not None:
        query = query.where(tuple_(Audit.at, Audit.id) < tuple_(after.at, after.id))
    try:
        return list(await db.scalars(query.order_by(Audit.at.desc(), Audit.id.desc()).limit(limit)))
    except SQLAlchemyError:
        raise DatabaseOperationError from None


async def insert_install_guide_event(db: AsyncSession, entry: Audit) -> None:
    stmt = (
        insert(Audit)
        .values(
            id=entry.id,
            event=entry.event,
            source=entry.source,
            subject_type=entry.subject_type,
            subject_id=entry.subject_id,
            request_id=entry.request_id,
            outcome=entry.outcome,
            reason_code=entry.reason_code,
            at=entry.at,
        )
        .on_conflict_do_nothing(
            index_elements=[Audit.event, Audit.request_id], index_where=text("event = 'install_guide_url_changed'")
        )
    )
    await db.execute(stmt)


async def replacement(db: AsyncSession, project: UUID, key: UUID, version: int) -> str | None:
    details = await db.scalar(
        select(Audit.details).where(
            Audit.project_id == project,
            Audit.subject_id == key,
            Audit.event == AuditEvent.ROUND_ASSIGNEES_CHANGED,
            Audit.details['afterVersion'].as_integer() == version,
        )
    )
    if (
        details
        and isinstance(details['before'], list)
        and len(details['before']) == 1
        and details['before'] != details['after']
    ):
        return str(details['reason'])
    return None
