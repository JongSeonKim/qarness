from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.system import model as system_model
from backend.app.system.crud import audit as audit_crud
from backend.app.system.domain.audit import AuditEvent, AuditOutcome, AuditRecord
from backend.app.system.domain.audit import AuditFilter as AuditFilter
from backend.app.system.domain.audit import AuditPosition as AuditPosition

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


def record_account_event(
    db: AsyncSession,
    *,
    request_id: UUID,
    event: str,
    source: str,
    actor_id: UUID | None = None,
    subject_id: UUID | None = None,
    reason_code: str | None = None,
    outcome: str = 'success',
) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event=event,
            source=source,
            actor_id=actor_id,
            subject_type='user',
            subject_id=subject_id,
            request_id=request_id,
            outcome=outcome,
            reason_code=reason_code,
        ),
    )


def record_project_assignments(
    db: AsyncSession, *, request_id: UUID, actor_id: UUID, subject_id: UUID, project_ids: list[UUID]
) -> None:
    for project_id in project_ids:
        audit_crud.insert_event(
            db,
            system_model.Audit(
                id=uuid4(),
                event=AuditEvent.PROJECT_ACCESS_CHANGED,
                source='s13',
                subject_type='user',
                request_id=request_id,
                outcome=AuditOutcome.SUCCESS,
                actor_id=actor_id,
                subject_id=subject_id,
                project_id=project_id,
            ),
        )


async def list_audit(
    db: AsyncSession,
    filters: AuditFilter,
    *,
    lower_bound: datetime | None,
    upper_bound: datetime,
    after: AuditPosition | None,
    limit: int,
) -> list[AuditRecord]:
    rows = await audit_crud.list_audit(
        db, filters, lower_bound=lower_bound, upper_bound=upper_bound, after=after, limit=limit
    )
    return [
        AuditRecord(
            row.id,
            row.at,
            row.source,
            row.event,
            row.outcome,
            row.subject_type,
            row.request_id,
            row.actor_id,
            row.subject_id,
            row.project_id,
            row.reason_code,
        )
        for row in rows
    ]


def record_project_event(
    db: AsyncSession, *, event: AuditEvent, project_id: UUID, actor_id: UUID, request_id: UUID
) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event=event,
            source='s13',
            subject_type='project',
            subject_id=project_id,
            project_id=project_id,
            actor_id=actor_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
        ),
    )


async def has_admin_creation(db: AsyncSession) -> bool:
    return await audit_crud.has_admin_creation(db)


def record_admin_creation(db: AsyncSession, account_id: UUID) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event='first_admin_created',
            source='server_cli',
            subject_type='user',
            subject_id=account_id,
            request_id=uuid4(),
            outcome='success',
        ),
    )


def record_author_key(db: AsyncSession, *, event: AuditEvent, actor_id: UUID, key_id: UUID, request_id: UUID) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event=event,
            source='web',
            subject_type='author_key',
            subject_id=key_id,
            actor_id=actor_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
        ),
    )


def record_proposal_decision(
    db: AsyncSession,
    *,
    approved: bool,
    actor_id: UUID,
    project_id: UUID,
    proposal_id: UUID,
    request_id: UUID,
    decided_at: datetime,
) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            at=decided_at,
            event=AuditEvent.PROPOSAL_APPROVED if approved else AuditEvent.PROPOSAL_REJECTED,
            source='web',
            subject_type='proposal',
            subject_id=proposal_id,
            actor_id=actor_id,
            project_id=project_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
        ),
    )
