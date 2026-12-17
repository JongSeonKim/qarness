from typing import TYPE_CHECKING

from backend.app.catalog.service import projects as catalog_projects
from backend.app.console.schema.catalog import (
    UserAccess,
)
from backend.app.system.service import audit, instance
from backend.app.user.service import accounts
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema.catalog import (
        ChangeRole,
        ProjectAssignments,
    )
    from backend.app.user.service.sessions import SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def read_user_access(db: AsyncSession) -> list[UserAccess]:
    memberships = await accounts.all_project_assignments(db)
    return [
        UserAccess(
            id=account.id,
            email=account.email_norm,
            role='admin' if role == 'admin' else 'user',
            project_ids=memberships.get(account.id, []),
        )
        for account, role in await accounts.list_humans(db)
        if account.email_norm is not None
    ]


async def write_user_access(
    identity: SessionIdentity,
    sessions: SessionFactory,
    account_id: UUID,
    body: ProjectAssignments,
    event_id: UUID,
) -> None:
    async with request_transaction(sessions) as db:
        await accounts.lock_accounts(db, [identity.account_id, account_id])
        actor = await user_sessions.recheck_session(db, identity, lock=False)
        await user_sessions.require_permission(db, actor, 'console.user.manage', admin=True)
        await _update_assignments(
            db,
            actor_id=actor.account.id,
            target_id=account_id,
            project_ids=body.project_ids,
            request_id=event_id,
        )


async def write_user_role(
    identity: SessionIdentity,
    sessions: SessionFactory,
    account_id: UUID,
    body: ChangeRole,
    event_id: UUID,
) -> None:
    async with request_transaction(sessions) as db:
        if await instance.read_instance_id(db, lock=True) is None:
            raise ContractFailureError('UNAVAILABLE')
        locked = await accounts.lock_accounts(db, [identity.account_id, account_id])
        actor = await user_sessions.recheck_session(db, identity, lock=False)
        await user_sessions.require_permission(db, actor, 'console.user.manage', admin=True)
        target = locked.get(account_id)
        if target is None or not await accounts.is_web_account(db, account_id):
            raise ContractFailureError('NOT_FOUND')
        try:
            changed = await accounts.change_human_role(db, target, body.role)
        except accounts.LastAdminRequiredError:
            raise ContractFailureError('LAST_ADMIN_REQUIRED') from None
        if changed:
            audit.record_account_event(
                db,
                event='role_changed',
                source='s13',
                actor_id=actor.account.id,
                subject_id=target.id,
                request_id=event_id,
            )


async def _update_assignments(
    db: AsyncSession,
    *,
    actor_id: UUID,
    target_id: UUID,
    project_ids: list[UUID],
    request_id: UUID,
) -> None:
    if not await accounts.is_web_account(db, target_id) or not await catalog_projects.active_projects_exist(
        db, project_ids
    ):
        raise ContractFailureError('NOT_FOUND')
    changed = await accounts.replace_project_assignments(db, target_id, set(project_ids))
    audit.record_project_assignments(
        db, request_id=request_id, actor_id=actor_id, subject_id=target_id, project_ids=sorted(changed)
    )
