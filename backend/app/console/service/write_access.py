from typing import TYPE_CHECKING

from backend.app.user.service import sessions

if TYPE_CHECKING:
    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession


async def recheck_write_permission(
    identity: SessionIdentity, db: AsyncSession, permission: str, *, admin: bool = False, lock: bool = True
) -> Principal:
    actor = await sessions.recheck_session(db, identity, lock=lock)
    await sessions.require_permission(db, actor, permission, admin=admin)
    return actor
