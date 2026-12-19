from typing import TYPE_CHECKING

from backend.app.catalog.service import projects as catalog_projects
from backend.app.console.schema.catalog import (
    UserAccess,
)
from backend.app.console.service import write_access
from backend.app.system.service import audit, instance
from backend.app.user.service import accounts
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
        actor = await write_access.recheck_write_permission(identity, db, 'console.user.manage', admin=True, lock=False)
        await _update_assignments(
            db,
            actor_id=actor.account.id,
            actor_role=actor.role,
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
        actor = await write_access.recheck_write_permission(identity, db, 'console.user.manage', admin=True, lock=False)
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
                actor_role=actor.role,
                actor_id=actor.account.id,
                subject_id=target.id,
                request_id=event_id,
            )


async def _update_assignments(
    db: AsyncSession,
    *,
    actor_id: UUID,
    actor_role: audit.ActorRole,
    target_id: UUID,
    project_ids: list[UUID],
    request_id: UUID,
) -> None:
    if not await accounts.is_web_account(db, target_id) or not await catalog_projects.active_projects_exist(
        db, project_ids
    ):
        raise ContractFailureError('NOT_FOUND')
    changed = await accounts.replace_project_assignments(db, target_id, set(project_ids))
    changed_ids = sorted(changed)
    project_names = await catalog_projects.project_names(db, changed_ids)
    audit.record_project_assignments(
        db,
        request_id=request_id,
        actor_id=actor_id,
        actor_role=actor_role,
        subject_id=target_id,
        project_ids=changed_ids,
        project_names=project_names,
    )
