from datetime import UTC, datetime
from typing import TYPE_CHECKING

from backend.app.catalog.service import projects as catalog_projects
from backend.app.console.crud import changes as changes_crud
from backend.app.console.schema.catalog import (
    ChangeRole,
    ProjectAssignments,
    UserAccess,
)
from backend.app.console.service import write_access
from backend.app.execution.service import rounds
from backend.app.system.service import audit, instance
from backend.app.user.service import accounts
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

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
    await _write(identity, sessions, account_id, body, event_id)


async def write_user_role(
    identity: SessionIdentity,
    sessions: SessionFactory,
    account_id: UUID,
    body: ChangeRole,
    event_id: UUID,
) -> None:
    await _write(identity, sessions, account_id, body, event_id)


async def disable_user(identity: SessionIdentity, sessions: SessionFactory, account_id: UUID, event_id: UUID) -> None:
    await _write(identity, sessions, account_id, None, event_id)


class _RetryLocksError(Exception):
    pass


async def _write(
    identity: SessionIdentity,
    sessions: SessionFactory,
    target: UUID,
    body: ProjectAssignments | ChangeRole | None,
    event: UUID,
) -> None:
    while True:
        try:
            async with request_transaction(sessions) as db:
                await _apply(db, identity, target, body, event)
        except _RetryLocksError:
            continue
        return


async def _apply(
    db: AsyncSession, identity: SessionIdentity, target: UUID, body: ProjectAssignments | ChangeRole | None, event: UUID
) -> None:
    if not isinstance(body, ProjectAssignments) and await instance.read_instance_id(db, lock=True) is None:
        raise ContractFailureError('UNAVAILABLE')
    participants = await rounds.participants(db, target)
    ids = {identity.account_id, target}
    for _, creator, member in participants:
        ids.update((creator, member))
    for project in {p for p, _, _ in participants}:
        ids.update(await accounts.managers(db, project))
    locked = await accounts.lock_accounts(db, sorted(ids))
    actor = await write_access.recheck_write_permission(identity, db, 'console.user.manage', admin=True, lock=False)
    if target not in locked or not await accounts.is_web_account(db, target):
        raise ContractFailureError('NOT_FOUND')
    now = datetime.now(UTC)
    if not isinstance(body, ProjectAssignments):
        try:
            if body is None:
                await accounts.disable(db, locked[target])
                await user_sessions.end_sessions(db, target, now=now)
            elif not await accounts.change_human_role(db, locked[target], body.role):
                return
        except accounts.LastAdminRequiredError:
            raise ContractFailureError('LAST_ADMIN_REQUIRED') from None
        audit.record_account_event(
            db,
            event='account_disabled' if body is None else 'role_changed',
            source='s13',
            actor_role=actor.role,
            actor_id=actor.account.id,
            subject_id=target,
            request_id=event,
        )
    affected = await rounds.lock_affected(db, target)
    if isinstance(body, ProjectAssignments):
        await _update_assignments(
            db,
            actor_id=actor.account.id,
            actor_role=actor.role,
            target_id=target,
            project_ids=body.project_ids,
            request_id=event,
        )
    await db.flush()
    await _replace(
        db, actor, target, affected, set(locked), event, now, 'account_disabled' if body is None else 'access_lost'
    )


async def _replace(
    db: AsyncSession,
    actor: user_sessions.Principal,
    target: UUID,
    affected: list[tuple[UUID, UUID]],
    locked: set[UUID],
    event: UUID,
    now: datetime,
    reason: str,
) -> None:
    signals = []
    recipients: set[UUID] = set()
    projects = {p for p, _ in affected}
    names = await catalog_projects.project_names(db, sorted(projects))
    readers = {p: await accounts.eligible_readers(db, p) for p in projects}
    managers = {p: await accounts.managers(db, p) & readers[p].keys() for p in projects}
    for project, key in affected:
        eligible = readers[project]
        if target in eligible:
            continue
        # Read membership after the ordered batch lock, including any change we waited for.
        row = (await rounds.read(db, project, '', key))[0]
        if row.phase == 'finalized' or target not in row.assignee_ids:
            continue
        if not {row.created_by, *row.assignee_ids, *managers[project]} <= locked:
            raise _RetryLocksError
        team = [u for u in row.assignee_ids if u != target]
        if not team:
            if row.created_by in eligible:
                team = [row.created_by]
            elif managers[project]:
                team = [min(managers[project])]
            else:
                raise ContractFailureError('ROUND_ASSIGNEE_REQUIRED')
        await rounds.update_round(db, project, row, actor.account.id, now, team=team)
        audit.record_round_team(
            db,
            actor_id=actor.account.id,
            actor_role=actor.role,
            project_id=project,
            project_name=names[project],
            round_id=key,
            request_id=event,
            users=team,
            before=row.assignee_ids,
            version=row.assignee_version + 1,
            reason=reason,
            now=now,
        )
        signals.append((project, key, row.version + 1))
        recipients.update(set(row.assignee_ids) ^ set(team))
    await changes_crud.record_changes(db, signals, recipients, now)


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
