from typing import TYPE_CHECKING

from backend.app.catalog.service import projects
from backend.app.console.schema import AccessibleProject, AdminCounts, ChangeOwnPassword, CurrentUser
from backend.app.console.service import account_workflows as service
from backend.app.user.service import accounts, passwords
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema import ChangeTemporaryPassword, Login
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def login_console(body: Login, sessions: SessionFactory, ip: str, event_id: UUID) -> service.LoginSuccess:
    async with request_transaction(sessions) as db:
        result = await service.login(db, body, ip=ip, request_id=event_id)
    if isinstance(result, ContractFailureError):
        raise result
    return result


async def current_user(db: AsyncSession, principal: user_sessions.Principal) -> CurrentUser:
    account = principal.account
    assert account.email_norm is not None
    admin = principal.role == 'admin'
    assigned = (
        []
        if admin
        else await projects.active_project_summaries(db, await user_sessions.assigned_projects(db, account.id))
    )
    return CurrentUser(
        id=account.id,
        email=account.email_norm,
        role=principal.role,
        is_admin=admin,
        all_projects_access=admin,
        accessible_projects=[
            AccessibleProject(id=project_id, key=key, name=name) for project_id, key, name in assigned
        ],
        admin_counts=AdminCounts(active_admin_count=await accounts.count_active_admins(db)) if admin else None,
    )


async def logout_console(identity: user_sessions.SessionIdentity | None, sessions: SessionFactory) -> None:
    if identity is None:
        return
    async with request_transaction(sessions) as db:
        try:
            principal = await user_sessions.recheck_session(db, identity, restricted_ok=True)
        except ContractFailureError as exc:
            if exc.status != 401:
                raise
        else:
            await user_sessions.revoke_session(db, principal.session.id, now=user_sessions.now_utc())


async def change_password(
    actor: user_sessions.Principal,
    body: ChangeOwnPassword | ChangeTemporaryPassword,
    sessions: SessionFactory,
    ip: str,
    event_id: UUID,
) -> user_sessions.IssuedSession:
    _require_password_input(body, restricted=actor.restricted)
    email = actor.account.email_norm
    hashed = await passwords.hash_password(body.new_password)
    limiter = passwords.FailureLimit(email, ip) if isinstance(body, ChangeOwnPassword) and email else None
    async with request_transaction(sessions) as db:
        if limiter is not None:
            await limiter.lock(db)
        principal = await user_sessions.recheck_session(db, actor.identity, restricted_ok=True)
        _require_password_input(body, restricted=principal.restricted)
        result = await service.change_password(
            db,
            principal,
            current_password=body.current_password if isinstance(body, ChangeOwnPassword) else None,
            new_password=body.new_password,
            hashed=hashed,
            limiter=limiter,
            request_id=event_id,
        )
    if isinstance(result, ContractFailureError):
        raise result
    return result


def _require_password_input(body: ChangeOwnPassword | ChangeTemporaryPassword, *, restricted: bool) -> None:
    if restricted == isinstance(body, ChangeOwnPassword):
        raise ContractFailureError('INVALID_PAYLOAD')
