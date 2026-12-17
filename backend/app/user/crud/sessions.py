from typing import TYPE_CHECKING

from sqlalchemy import select, update

from backend.app.user.model import Account, AccountRole, WebSession

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


def insert_session(db: AsyncSession, session: WebSession) -> None:
    db.add(session)


async def lock_session_account(db: AsyncSession, session_id: UUID, digest: str) -> None:
    await db.execute(
        select(Account.id)
        .join(WebSession, WebSession.account_id == Account.id)
        .where(WebSession.id == session_id, WebSession.digest == digest)
        .with_for_update(of=Account)
    )


async def find_session_account(
    db: AsyncSession, session_id: UUID, digest: str
) -> tuple[Account, WebSession, str] | None:
    query = (
        select(Account, WebSession, AccountRole.role)
        .join(WebSession, WebSession.account_id == Account.id)
        .join(AccountRole, AccountRole.account_id == Account.id)
        .where(
            WebSession.id == session_id,
            WebSession.digest == digest,
            WebSession.revoked_at.is_(None),
            WebSession.epoch == Account.session_epoch,
            Account.kind == 'human',
            Account.status == 'active',
            AccountRole.role.in_(('admin', 'user')),
        )
        .order_by(AccountRole.role)
        .limit(1)
        .execution_options(populate_existing=True)
    )
    row = (await db.execute(query)).first()
    if row is None:
        return None
    account, session, role = row
    return account, session, role


async def revoke_account_sessions(db: AsyncSession, account_id: UUID, *, now: datetime) -> None:
    await db.execute(
        update(WebSession)
        .where(WebSession.account_id == account_id, WebSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


async def revoke_session(db: AsyncSession, session_id: UUID, *, now: datetime) -> None:
    await db.execute(
        update(WebSession).where(WebSession.id == session_id, WebSession.revoked_at.is_(None)).values(revoked_at=now)
    )
