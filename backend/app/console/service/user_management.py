from typing import TYPE_CHECKING

from backend.app.console.schema import User
from backend.app.console.service import account_workflows as service
from backend.app.system.service import audit
from backend.app.user.service import accounts, passwords
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema import CreateUser, ReissuePassword, TemporaryPassword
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
    temporary, hashed = await passwords.new_temporary()
    try:
        async with request_transaction(sessions) as db:
            actor = await user_sessions.recheck_session(db, identity)
            await user_sessions.require_permission(db, actor, 'console.user.manage', admin=True)
            return await service.create_user(
                db,
                email=body.email,
                projects=body.project_ids,
                temporary=temporary,
                hashed=hashed,
                actor_id=actor_id,
                request_id=event_id,
            )
    except ContractFailureError as exc:
        async with request_transaction(sessions) as db:
            audit.record_account_event(
                db,
                request_id=event_id,
                source='s13',
                event='user_created',
                actor_id=actor_id,
                reason_code=exc.code,
                outcome='rejected',
            )
        raise


async def reissue_password(
    identity: user_sessions.SessionIdentity,
    user_id: UUID,
    body: ReissuePassword,
    sessions: SessionFactory,
    event_id: UUID,
) -> TemporaryPassword:
    actor_id = identity.account_id
    temporary, hashed = await passwords.new_temporary()
    try:
        async with request_transaction(sessions) as db:
            locked = await accounts.lock_accounts(db, [actor_id, user_id])
            actor = await user_sessions.recheck_session(db, identity, lock=False)
            await user_sessions.require_permission(db, actor, 'console.user.manage', admin=True)
            return await service.reissue_password(
                db,
                user_id,
                locked,
                actor_id=actor_id,
                version=body.expected_version,
                temporary=temporary,
                hashed=hashed,
                request_id=event_id,
            )
    except ContractFailureError as exc:
        async with request_transaction(sessions) as db:
            audit.record_account_event(
                db,
                request_id=event_id,
                source='s13',
                event='password_reset_admin',
                actor_id=actor_id,
                subject_id=user_id,
                reason_code=exc.code,
                outcome='rejected',
            )
        raise
