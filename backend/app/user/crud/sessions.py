from typing import TYPE_CHECKING

from sqlalchemy import func, select, update

from backend.app.user.model import (
    Account,
    AccountPermission,
    AccountProject,
    AccountRole,
    RolePermission,
    WebSession,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy import Select

    from backend.database import AsyncSession


def insert_session(db: AsyncSession, session: WebSession) -> None:
    db.add(session)


def _active_session() -> Select[Account, WebSession, str]:
    return (
        select(Account, WebSession, AccountRole.role)
        .join(WebSession, WebSession.account_id == Account.id)
        .join(AccountRole, AccountRole.account_id == Account.id)
        .where(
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


async def find_session_account(
    db: AsyncSession, session_id: UUID, digest: str
) -> tuple[Account, WebSession, str] | None:
    query = _active_session().where(WebSession.id == session_id, WebSession.digest == digest)
    row = (await db.execute(query)).first()
    return (row[0], row[1], row[2]) if row is not None else None


async def reload_session_account(
    db: AsyncSession, account_id: UUID, session_id: UUID
) -> tuple[Account, WebSession, str] | None:
    query = _active_session().where(WebSession.id == session_id, Account.id == account_id)
    row = (await db.execute(query)).first()
    return (row[0], row[1], row[2]) if row is not None else None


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


async def read_live_sessions(
    db: AsyncSession, session_ids: list[UUID], *, permission: str, now: datetime
) -> list[tuple[UUID, UUID, str, bool, list[UUID]]]:
    """Every full session still usable, with its role, whether it holds ``permission`` and its projects.

    A person with several roles appears once per role, the admin role first.
    """
    inherited = (
        select(RolePermission.code)
        .where(RolePermission.role == AccountRole.role, RolePermission.code == permission)
        .exists()
    )
    override = (
        select(AccountPermission.effect)
        .where(AccountPermission.account_id == Account.id, AccountPermission.code == permission)
        .scalar_subquery()
    )
    projects = func.array(
        select(AccountProject.project_id).where(AccountProject.account_id == Account.id).scalar_subquery()
    )
    query = (
        _active_session()
        .with_only_columns(
            WebSession.id,
            Account.id,
            AccountRole.role,
            func.coalesce(override == 'allow', inherited),
            projects,
        )
        .where(
            WebSession.id.in_(session_ids),
            WebSession.scope == 'full',
            Account.must_change_password.is_(False),
            WebSession.expires_at > now,
        )
        .order_by(None)
        .order_by(WebSession.id, AccountRole.role)
        .limit(None)
    )
    return [(row[0], row[1], row[2], row[3], list(row[4])) for row in await db.execute(query)]
