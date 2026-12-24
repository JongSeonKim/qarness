from typing import TYPE_CHECKING
from uuid import uuid4

from backend.app.system import model as system_model
from backend.app.system.crud import audit as audit_crud
from backend.app.system.domain.audit import NO_ACCOUNT_SOURCES as NO_ACCOUNT_SOURCES
from backend.app.system.domain.audit import ActorRole as ActorRole
from backend.app.system.domain.audit import (
    AuditEvent,
    AuditOutcome,
    AuditRecord,
    stored_actor_role,
    stored_project_name,
)
from backend.app.system.domain.audit import AuditFilter as AuditFilter
from backend.app.system.domain.audit import AuditPosition as AuditPosition

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


def _metadata(*, actor_role: ActorRole | None, project_name: str | None = None) -> dict[str, object]:
    metadata: dict[str, object] = {}
    if actor_role is not None:
        metadata['actorRole'] = actor_role
    if project_name is not None:
        metadata['projectName'] = project_name
    return metadata


def record_account_event(
    db: AsyncSession,
    *,
    request_id: UUID,
    event: str,
    source: str,
    actor_role: ActorRole | None,
    actor_id: UUID | None = None,
    subject_id: UUID | None = None,
    reason_code: str | None = None,
    outcome: str = 'success',
    at: datetime | None = None,
) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            # Left out, the database stamps the row itself.
            **({} if at is None else {'at': at}),
            event=event,
            source=source,
            actor_id=actor_id,
            subject_type='user',
            subject_id=subject_id,
            request_id=request_id,
            outcome=outcome,
            reason_code=reason_code,
            details=_metadata(actor_role=actor_role),
        ),
    )


def record_project_assignments(
    db: AsyncSession,
    *,
    request_id: UUID,
    actor_id: UUID,
    actor_role: ActorRole,
    subject_id: UUID,
    project_ids: list[UUID],
    project_names: Mapping[UUID, str],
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
                details=_metadata(actor_role=actor_role, project_name=project_names.get(project_id)),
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
            stored_actor_role(row.actor_id, row.source, row.details),
            stored_project_name(row.project_id, row.details),
        )
        for row in rows
    ]


def record_project_event(
    db: AsyncSession,
    *,
    event: AuditEvent,
    project_id: UUID,
    project_name: str,
    actor_id: UUID,
    actor_role: ActorRole,
    request_id: UUID,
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
            details=_metadata(actor_role=actor_role, project_name=project_name),
        ),
    )


def record_category_event(
    db: AsyncSession,
    *,
    event: AuditEvent,
    category_id: UUID,
    project_id: UUID,
    project_name: str,
    actor_id: UUID,
    actor_role: ActorRole,
    request_id: UUID,
    private: Mapping[str, object],
) -> None:
    """Record a category change. ``private`` is kept with the event and never returned by the audit view."""
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event=event,
            source='s13',
            subject_type='tc_category',
            subject_id=category_id,
            project_id=project_id,
            actor_id=actor_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
            details={**_metadata(actor_role=actor_role, project_name=project_name), **private},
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


def record_author_key(
    db: AsyncSession,
    *,
    event: AuditEvent,
    actor_id: UUID,
    actor_role: ActorRole,
    key_id: UUID,
    request_id: UUID,
) -> None:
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
            details=_metadata(actor_role=actor_role),
        ),
    )


def record_daemon_connection(
    db: AsyncSession,
    *,
    event: AuditEvent,
    actor_id: UUID,
    actor_role: ActorRole,
    subject_id: UUID,
    request_id: UUID,
    at: datetime,
    source: str = 'web',
) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            at=at,
            event=event,
            source=source,
            subject_type='device',
            subject_id=subject_id,
            actor_id=actor_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
            details=_metadata(actor_role=actor_role),
        ),
    )


def record_defaults_saved(
    db: AsyncSession, *, actor_id: UUID, actor_role: ActorRole, request_id: UUID, at: datetime
) -> None:
    """Record that a person saved their own profile or provider setting, without what was saved."""
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            at=at,
            event=AuditEvent.DEFAULTS_SAVED,
            source='web',
            subject_type='user',
            subject_id=actor_id,
            actor_id=actor_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
            details=_metadata(actor_role=actor_role),
        ),
    )


def record_proposal_decision(
    db: AsyncSession,
    *,
    approved: bool,
    actor_id: UUID,
    actor_role: ActorRole,
    project_id: UUID,
    project_name: str,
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
            details=_metadata(actor_role=actor_role, project_name=project_name),
        ),
    )


def record_round_team(
    db: AsyncSession,
    *,
    actor_id: UUID,
    actor_role: ActorRole,
    project_id: UUID,
    project_name: str,
    round_id: UUID,
    request_id: UUID,
    users: list[UUID],
    now: datetime,
    before: list[UUID],
    version: int,
    reason: str,
) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event=AuditEvent.ROUND_ASSIGNEES_CHANGED,
            at=now,
            source='web',
            actor_id=actor_id,
            subject_type='round',
            subject_id=round_id,
            project_id=project_id,
            request_id=request_id,
            outcome=AuditOutcome.SUCCESS,
            details=_metadata(actor_role=actor_role, project_name=project_name)
            | {
                'reason': reason,
                'before': [str(user) for user in before],
                'after': [str(user) for user in users],
                'beforeVersion': version - 1,
                'afterVersion': version,
            },
        ),
    )


async def replacement(db: AsyncSession, project: UUID, key: UUID, version: int) -> str | None:
    return await audit_crud.replacement(db, project, key, version)
