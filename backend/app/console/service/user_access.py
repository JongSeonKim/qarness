from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from backend.app.catalog.service import projects as catalog_projects
from backend.app.console.crud import changes as changes_crud
from backend.app.console.schema.catalog import (
    ChangeRole,
    ProjectAssignments,
    UserAccess,
)
from backend.app.console.service import environment, task_wake, write_access
from backend.app.console.service.user_manager import Rejection, audit_rejection, recheck_user_manager
from backend.app.execution.service import device_work as execution_work
from backend.app.execution.service import dispatch, launches, rounds
from backend.app.system.service import audit, instance
from backend.app.user.service import accounts, daemon_control
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema import ReissuePassword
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


async def disable_user(
    identity: SessionIdentity,
    sessions: SessionFactory,
    account_id: UUID,
    body: ReissuePassword,
    event_id: UUID,
    *,
    review_dispatch_enabled: bool,
    wake: task_wake.Wake,
) -> None:
    rejection = Rejection(event_id, identity.account_id, 'account_disabled', subject_id=account_id)
    command = _Disable(body.expected_version, review_dispatch_enabled, wake, rejection)
    async with audit_rejection(sessions, rejection):
        await _write(identity, sessions, account_id, command, event_id)


@dataclass(frozen=True, slots=True)
class _Disable:
    expected_version: int
    review_dispatch_enabled: bool
    wake: task_wake.Wake
    rejection: Rejection


class _RetryLocksError(Exception):
    pass


async def _write(
    identity: SessionIdentity,
    sessions: SessionFactory,
    target: UUID,
    body: ProjectAssignments | ChangeRole | _Disable,
    event: UUID,
) -> None:
    while True:
        try:
            async with request_transaction(sessions) as db:
                await _apply(db, identity, target, body, event)
                woken = await task_wake.targets(db)
        except _RetryLocksError:
            continue
        if isinstance(body, _Disable):
            body.wake(woken)
        return


async def _apply(
    db: AsyncSession,
    identity: SessionIdentity,
    target: UUID,
    body: ProjectAssignments | ChangeRole | _Disable,
    event: UUID,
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
    actor = await _recheck_actor(db, identity, body)
    if target not in locked or not await accounts.is_web_account(db, target):
        raise ContractFailureError('NOT_FOUND')
    now = datetime.now(UTC)
    if isinstance(body, _Disable):
        now = await _disable(db, actor, locked[target], body.expected_version, event)
    elif isinstance(body, ChangeRole) and not await _change_role(db, actor, locked[target], body.role, event):
        return
    # A changed role reads another set of projects.
    access_changed = isinstance(body, ChangeRole)
    disabled = isinstance(body, _Disable)
    waiting = await execution_work.unstarted_rounds(db, target) if disabled else set()
    affected = await rounds.lock_affected(db, target, shared=waiting)
    returned = await execution_work.withdraw_unstarted(db, target, now=now) if disabled else []
    if isinstance(body, ProjectAssignments):
        if not await _update_assignments(
            db, actor_id=actor.account.id, actor_role=actor.role, target_id=target, body=body, request_id=event
        ):
            return
        # An administrator reads every project whatever is assigned.
        access_changed = await accounts.find_human_role(db, target) != 'admin'
    await db.flush()
    reason = 'account_disabled' if disabled else 'access_lost'
    replaced, recipients = await _replace(db, actor, target, affected, set(locked), event, now, reason)
    if isinstance(body, _Disable):
        # Takes the stream heads, so nothing else is locked after it.
        await environment.publish_view(
            db,
            target,
            now=now,
            review_dispatch_enabled=body.review_dispatch_enabled,
            changes=launches.Changes(replaced, returned, dispatch.work_of(returned)),
            inbox=recipients,
        )
    else:
        await changes_crud.record_changes(
            db,
            [(item.project_id, item.round_id, item.version) for item in replaced],
            recipients,
            now,
            work={target: {'access'}} if access_changed else None,
        )


async def _recheck_actor(
    db: AsyncSession, identity: SessionIdentity, body: ProjectAssignments | ChangeRole | _Disable
) -> user_sessions.Principal:
    """Judge the administrator again under the account locks already held."""
    if isinstance(body, _Disable):
        return await recheck_user_manager(identity, db, body.rejection, lock=False)
    return await write_access.recheck_write_permission(identity, db, 'console.user.manage', admin=True, lock=False)


async def _disable(
    db: AsyncSession,
    actor: user_sessions.Principal,
    target: accounts.AccountSummary,
    expected_version: int,
    event: UUID,
) -> datetime:
    """End the account, its sessions and its PC connection, and return the time they all ended at."""
    # Refusing the actor's own account also keeps one active administrator.
    if target.id == actor.account.id:
        raise ContractFailureError('FORBIDDEN')
    if target.status != 'active' or target.session_epoch != expected_version:
        raise ContractFailureError('STALE_REVISION')
    await accounts.disable(db, target.id)
    # The owner and registration locks come before the round locks, and the time is read under them.
    retired = await user_daemon.retire_for_disabled_account(db, target.id)
    now = retired.retired_at if retired is not None else daemon_control.now_utc()
    await user_sessions.end_sessions(db, target.id, now=now)
    audit.record_account_event(
        db,
        event='account_disabled',
        source='s13',
        actor_role=actor.role,
        actor_id=actor.account.id,
        subject_id=target.id,
        request_id=event,
        at=now,
    )
    if retired is not None:
        audit.record_daemon_connection(
            db,
            event=audit.AuditEvent.DAEMON_REVOKED,
            source='s13',
            actor_id=actor.account.id,
            actor_role=actor.role,
            subject_id=user_daemon.device_subject_id(target.id, retired.device_id),
            request_id=event,
            at=now,
        )
    return now


async def _change_role(
    db: AsyncSession, actor: user_sessions.Principal, target: accounts.AccountSummary, role: str, event: UUID
) -> bool:
    try:
        if not await accounts.change_human_role(db, target, role):
            return False
    except accounts.LastAdminRequiredError:
        raise ContractFailureError('LAST_ADMIN_REQUIRED') from None
    audit.record_account_event(
        db,
        event='role_changed',
        source='s13',
        actor_role=actor.role,
        actor_id=actor.account.id,
        subject_id=target.id,
        request_id=event,
    )
    return True


async def _replace(
    db: AsyncSession,
    actor: user_sessions.Principal,
    target: UUID,
    affected: list[tuple[UUID, UUID]],
    locked: set[UUID],
    event: UUID,
    now: datetime,
    reason: str,
) -> tuple[list[launches.RoundChange], set[UUID]]:
    """Take the user off the open rounds they may no longer read; return the changed rounds and who to tell."""
    signals: list[launches.RoundChange] = []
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
        signals.append(launches.RoundChange(project, key, row.version + 1))
        recipients.update(set(row.assignee_ids) ^ set(team))
    return signals, recipients


async def _update_assignments(
    db: AsyncSession,
    *,
    actor_id: UUID,
    actor_role: audit.ActorRole,
    target_id: UUID,
    body: ProjectAssignments,
    request_id: UUID,
) -> bool:
    """Replace the assignments the administrator saw and report whether any project was added or removed.

    The caller holds the target's account lock, so the assignments cannot change after they are compared.
    """
    current = set(await user_sessions.assigned_projects(db, target_id))
    requested = set(body.project_ids)
    # A save sent again after its answer was lost finds its own result, not a conflict.
    if requested == current:
        return False
    if set(body.expected_project_ids) != current:
        raise ContractFailureError('STALE_REVISION')
    if not await catalog_projects.active_projects_exist(db, body.project_ids):
        raise ContractFailureError('NOT_FOUND')
    changed = await accounts.replace_project_assignments(db, target_id, requested)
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
    return True
