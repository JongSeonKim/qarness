"""Checks and rejection audit shared by the administrator's account actions."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.system.service import audit
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from uuid import UUID

    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


@dataclass(slots=True)
class Rejection:
    request_id: UUID
    actor_id: UUID
    event: str
    subject_id: UUID | None = None
    actor_role: audit.ActorRole | None = None


async def recheck_user_manager(
    identity: SessionIdentity, db: AsyncSession, rejection: Rejection, *, lock: bool = True
) -> Principal:
    actor = await user_sessions.recheck_session(db, identity, lock=lock)
    rejection.actor_role = actor.role
    await user_sessions.require_permission(db, actor, 'console.user.manage', admin=True)
    return actor


@asynccontextmanager
async def audit_rejection(sessions: SessionFactory, rejection: Rejection) -> AsyncGenerator[None]:
    """Record a refused action in its own transaction, after the change has rolled back."""
    try:
        yield
    except ContractFailureError as exc:
        async with request_transaction(sessions) as db:
            audit.record_account_event(
                db,
                request_id=rejection.request_id,
                source='s13',
                event=rejection.event,
                actor_role=rejection.actor_role,
                actor_id=rejection.actor_id,
                subject_id=rejection.subject_id,
                reason_code=exc.code,
                outcome='rejected',
            )
        raise
