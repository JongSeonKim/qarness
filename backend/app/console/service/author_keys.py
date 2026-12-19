from typing import TYPE_CHECKING

from backend.app.console.schema.author_keys import Issued, KeyStatus
from backend.app.system.service import audit
from backend.app.user.service import author_keys, sessions
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.user.service.sessions import SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def read_status(db: AsyncSession, owner_id: UUID) -> KeyStatus | None:
    key = await author_keys.read_status(db, owner_id)
    return KeyStatus.model_validate(key, from_attributes=True) if key is not None else None


async def issue(identity: SessionIdentity, factory: SessionFactory, request_id: UUID) -> Issued:
    async with request_transaction(factory) as db:
        actor = await sessions.recheck_session(db, identity)
        key = await author_keys.issue(db, actor.account.id, now=sessions.now_utc())
        audit.record_author_key(
            db,
            event=audit.AuditEvent.AUTHOR_KEY_ISSUED,
            actor_id=actor.account.id,
            actor_role=actor.role,
            key_id=key.key_id,
            request_id=request_id,
        )
        return Issued.model_validate(key, from_attributes=True)


async def rotate(identity: SessionIdentity, factory: SessionFactory, key_id: UUID, request_id: UUID) -> Issued:
    async with request_transaction(factory) as db:
        actor = await sessions.recheck_session(db, identity)
        key = await author_keys.rotate(db, actor.account.id, key_id, now=sessions.now_utc())
        audit.record_author_key(
            db,
            event=audit.AuditEvent.AUTHOR_KEY_ROTATED,
            actor_id=actor.account.id,
            actor_role=actor.role,
            key_id=key.key_id,
            request_id=request_id,
        )
        return Issued.model_validate(key, from_attributes=True)


async def revoke(identity: SessionIdentity, factory: SessionFactory, key_id: UUID, request_id: UUID) -> None:
    async with request_transaction(factory) as db:
        actor = await sessions.recheck_session(db, identity)
        await author_keys.revoke(db, actor.account.id, key_id, now=sessions.now_utc())
        audit.record_author_key(
            db,
            event=audit.AuditEvent.AUTHOR_KEY_REVOKED,
            actor_id=actor.account.id,
            actor_role=actor.role,
            key_id=key_id,
            request_id=request_id,
        )
