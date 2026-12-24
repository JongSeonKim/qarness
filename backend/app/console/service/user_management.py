from typing import TYPE_CHECKING

from backend.app.catalog.service import projects as catalog_projects
from backend.app.console.schema import TemporaryPassword, User
from backend.app.console.service.user_manager import Rejection, audit_rejection, recheck_user_manager
from backend.app.system.service import audit
from backend.app.user.service import accounts, author_keys, passwords
from backend.app.user.service import sessions as user_sessions
from backend.app.user.service.accounts import (
    AccountEmailInUseError,
    create_temporary_user,
    find_human,
    is_web_account,
    reset_temporary,
)
from backend.app.user.service.passwords import (
    TEMPORARY_TTL,
)
from backend.app.user.service.sessions import (
    now_utc,
)
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema import CreateUser, ReissuePassword
    from backend.app.user.service.accounts import LockedAccounts
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def list_users(db: AsyncSession) -> list[User]:
    return [
        User(
            user_id=account.id,
            email=account.email_norm,
            role='admin' if role == 'admin' else 'user',
            status='active' if account.status == 'active' else 'disabled',
            must_change_password=account.must_change_password,
            expires_at=account.temporary_password_expires_at,
            version=account.session_epoch,
        )
        for account, role in await accounts.list_humans(db)
        if account.email_norm is not None
    ]


async def create_user(
    identity: user_sessions.SessionIdentity, body: CreateUser, sessions: SessionFactory, event_id: UUID
) -> TemporaryPassword:
    actor_id = identity.account_id
    rejection = Rejection(event_id, actor_id, 'user_created')
    temporary, hashed = await passwords.new_temporary()
    async with (
        audit_rejection(sessions, rejection),
        request_transaction(sessions) as db,
    ):
        actor = await recheck_user_manager(identity, db, rejection)
        return await _create_user(
            db,
            email=body.email,
            projects=body.project_ids,
            temporary=temporary,
            hashed=hashed,
            actor_id=actor.account.id,
            actor_role=actor.role,
            request_id=event_id,
        )


async def reissue_password(
    identity: user_sessions.SessionIdentity,
    user_id: UUID,
    body: ReissuePassword,
    sessions: SessionFactory,
    event_id: UUID,
) -> TemporaryPassword:
    actor_id = identity.account_id
    rejection = Rejection(event_id, actor_id, 'password_reset_admin', subject_id=user_id)
    temporary, hashed = await passwords.new_temporary()
    async with (
        audit_rejection(sessions, rejection),
        request_transaction(sessions) as db,
    ):
        locked = await accounts.lock_accounts(db, [actor_id, user_id])
        actor = await recheck_user_manager(identity, db, rejection, lock=False)
        return await _reissue_password(
            db,
            user_id,
            locked,
            actor_id=actor.account.id,
            actor_role=actor.role,
            version=body.expected_version,
            temporary=temporary,
            hashed=hashed,
            request_id=event_id,
        )


async def reactivate_user(
    identity: user_sessions.SessionIdentity,
    user_id: UUID,
    body: ReissuePassword,
    sessions: SessionFactory,
    event_id: UUID,
) -> TemporaryPassword:
    actor_id = identity.account_id
    rejection = Rejection(event_id, actor_id, 'account_enabled', subject_id=user_id)
    temporary, hashed = await passwords.new_temporary()
    async with (
        audit_rejection(sessions, rejection),
        request_transaction(sessions) as db,
    ):
        locked = await accounts.lock_accounts(db, [actor_id, user_id])
        actor = await recheck_user_manager(identity, db, rejection, lock=False)
        return await _reactivate_user(
            db,
            user_id,
            locked,
            actor_id=actor.account.id,
            actor_role=actor.role,
            version=body.expected_version,
            temporary=temporary,
            hashed=hashed,
            request_id=event_id,
        )


async def _create_user(
    db: AsyncSession,
    *,
    email: str,
    projects: list[UUID],
    temporary: str,
    hashed: str,
    actor_id: UUID,
    actor_role: audit.ActorRole,
    request_id: UUID,
) -> TemporaryPassword:
    if not await catalog_projects.active_projects_exist(db, projects):
        raise ContractFailureError('NOT_FOUND')
    if await find_human(db, email) is not None:
        raise ContractFailureError('EMAIL_IN_USE')
    now = now_utc()
    try:
        user_id = await create_temporary_user(db, email=email, hashed=hashed, projects=projects, now=now)
    except AccountEmailInUseError:
        raise ContractFailureError('EMAIL_IN_USE') from None
    project_names = await catalog_projects.project_names(db, projects)
    audit.record_account_event(
        db,
        request_id=request_id,
        event='user_created',
        source='s13',
        actor_role=actor_role,
        actor_id=actor_id,
        subject_id=user_id,
    )
    audit.record_project_assignments(
        db,
        request_id=request_id,
        actor_id=actor_id,
        actor_role=actor_role,
        subject_id=user_id,
        project_ids=projects,
        project_names=project_names,
    )
    return TemporaryPassword(user_id=user_id, temporary_password=temporary, expires_at=now + TEMPORARY_TTL, version=1)


async def _reissue_password(
    db: AsyncSession,
    target_id: UUID,
    targets: LockedAccounts,
    *,
    actor_id: UUID,
    actor_role: audit.ActorRole,
    version: int,
    temporary: str,
    hashed: str,
    request_id: UUID,
) -> TemporaryPassword:
    if target_id == actor_id:
        raise ContractFailureError('SELF_RESET_FORBIDDEN')
    target = targets.get(target_id)
    if target is None or not await is_web_account(db, target_id):
        raise ContractFailureError('NOT_FOUND')
    if target.status != 'active':
        raise ContractFailureError('ACCOUNT_DISABLED')
    if target.session_epoch != version:
        raise ContractFailureError('STALE_REVISION')
    now = now_utc()
    new_version = await reset_temporary(db, target.id, hashed=hashed, now=now)
    audit.record_account_event(
        db,
        request_id=request_id,
        event='password_reset_admin',
        source='s13',
        actor_role=actor_role,
        actor_id=actor_id,
        subject_id=target_id,
    )
    return TemporaryPassword(
        user_id=target_id, temporary_password=temporary, expires_at=now + TEMPORARY_TTL, version=new_version
    )


async def _reactivate_user(
    db: AsyncSession,
    target_id: UUID,
    targets: LockedAccounts,
    *,
    actor_id: UUID,
    actor_role: audit.ActorRole,
    version: int,
    temporary: str,
    hashed: str,
    request_id: UUID,
) -> TemporaryPassword:
    if target_id == actor_id:
        raise ContractFailureError('FORBIDDEN')
    target = targets.get(target_id)
    if target is None or not await is_web_account(db, target_id):
        raise ContractFailureError('NOT_FOUND')
    if target.status != 'disabled' or target.session_epoch != version:
        raise ContractFailureError('STALE_REVISION')
    now = now_utc()
    await author_keys.revoke_owner_keys(db, target_id, now=now)
    await accounts.activate(db, target.id)
    new_version = await reset_temporary(db, target.id, hashed=hashed, now=now)
    audit.record_account_event(
        db,
        request_id=request_id,
        event='account_enabled',
        source='s13',
        actor_role=actor_role,
        actor_id=actor_id,
        subject_id=target_id,
    )
    return TemporaryPassword(
        user_id=target_id, temporary_password=temporary, expires_at=now + TEMPORARY_TTL, version=new_version
    )
