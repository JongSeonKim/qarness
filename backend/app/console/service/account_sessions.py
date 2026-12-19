from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.catalog.service import projects
from backend.app.console.schema import AccessibleProject, AdminCounts, ChangeOwnPassword, CurrentUser, LoginResult
from backend.app.system.service import audit
from backend.app.user.service import accounts, passwords
from backend.app.user.service import sessions as user_sessions
from backend.app.user.service.accounts import (
    find_human,
    is_web_account,
)
from backend.app.user.service.passwords import (
    FailureLimit,
    replace_password,
    verify_password,
)
from backend.app.user.service.sessions import (
    IssuedSession,
    Principal,
    issue_session,
    now_utc,
)
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import open_request_session, request_transaction

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from datetime import datetime
    from uuid import UUID

    from backend.app.console.schema import ChangeTemporaryPassword, Login
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


@dataclass(frozen=True, slots=True)
class LoginSuccess:
    result: LoginResult
    session: IssuedSession


class _CommitBeforeRejectError(ContractFailureError):
    """A rejection whose transaction must commit before the error leaves the use case."""


@asynccontextmanager
async def _session_transaction(sessions: SessionFactory) -> AsyncGenerator[AsyncSession]:
    rejection = None
    async with request_transaction(sessions) as db:
        try:
            yield db
        except _CommitBeforeRejectError as exc:
            rejection = exc
    if rejection is not None:
        raise rejection


async def login_console(body: Login, sessions: SessionFactory, ip: str, event_id: UUID) -> LoginSuccess:
    async with _session_transaction(sessions) as db:
        return await _login(db, body, ip=ip, request_id=event_id)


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
    identity: user_sessions.SessionIdentity,
    body: ChangeOwnPassword | ChangeTemporaryPassword,
    sessions: SessionFactory,
    ip: str,
    event_id: UUID,
) -> user_sessions.IssuedSession:
    async with open_request_session(sessions) as db:
        actor = await user_sessions.recheck_session(db, identity, restricted_ok=True, lock=False)
        _require_password_input(body, restricted=actor.restricted)
        email = actor.account.email_norm
    hashed = await passwords.hash_password(body.new_password)
    limiter = passwords.FailureLimit(email, ip) if isinstance(body, ChangeOwnPassword) and email else None
    async with _session_transaction(sessions) as db:
        if limiter is not None:
            await limiter.lock(db)
        principal = await user_sessions.recheck_session(db, identity, restricted_ok=True)
        _require_password_input(body, restricted=principal.restricted)
        return await _change_password(
            db,
            principal,
            current_password=body.current_password if isinstance(body, ChangeOwnPassword) else None,
            new_password=body.new_password,
            hashed=hashed,
            limiter=limiter,
            started_at=now_utc(),
            request_id=event_id,
        )


def _require_password_input(body: ChangeOwnPassword | ChangeTemporaryPassword, *, restricted: bool) -> None:
    if restricted == isinstance(body, ChangeOwnPassword):
        raise ContractFailureError('INVALID_PAYLOAD')


async def _login(db: AsyncSession, credentials: Login, *, ip: str, request_id: UUID) -> LoginSuccess:
    limiter = FailureLimit(credentials.email, ip)
    await limiter.lock(db)
    now = now_utc()
    retry = await limiter.retry_after(db, now=now)
    if retry:
        audit.record_account_event(
            db,
            request_id=request_id,
            event='login',
            source='web',
            actor_role=None,
            reason_code='RATE_LIMITED',
            outcome='rejected',
        )
        raise _CommitBeforeRejectError('RATE_LIMITED', retry_after=retry)

    account = await find_human(db, credentials.email, lock=True)
    active = (
        account is not None
        and account.status == 'active'
        and account.temporary_password_used_at is None
        and await is_web_account(db, account.id)
    )
    matched = await verify_password(credentials.password, account.password_hash if active and account else None)
    now = now_utc()
    if not matched or account is None:
        code = 'INVALID_CREDENTIALS'
    elif account.temporary_password_expires_at is not None and now >= account.temporary_password_expires_at:
        code = 'TEMPORARY_PASSWORD_EXPIRED'
    else:
        if account.must_change_password:
            await accounts.consume_temporary_password(db, account.id, now)
        session = issue_session(db, account, now=now)
        account_role = await accounts.find_human_role(db, account.id)
        assert account_role is not None
        audit.record_account_event(
            db,
            request_id=request_id,
            event='login',
            source='web',
            actor_role=account_role,
            actor_id=account.id,
            subject_id=account.id,
        )
        return LoginSuccess(LoginResult(user_id=account.id, must_change_password=account.must_change_password), session)

    await limiter.record(db, now=now)
    audit.record_account_event(
        db,
        request_id=request_id,
        event='login',
        source='web',
        actor_role=None,
        reason_code=code,
        outcome='rejected',
    )
    raise _CommitBeforeRejectError(code)


async def _change_password(
    db: AsyncSession,
    principal: Principal,
    *,
    current_password: str | None,
    new_password: str,
    hashed: str,
    limiter: FailureLimit | None,
    started_at: datetime,
    request_id: UUID,
) -> IssuedSession:
    account = principal.account
    retry = await limiter.retry_after(db, now=started_at) if limiter is not None else 0
    if retry:
        code = 'RATE_LIMITED'
    elif limiter is not None and not await verify_password(current_password or '', account.password_hash):
        code = 'INVALID_CREDENTIALS'
    elif await verify_password(new_password, account.password_hash):
        code = 'INVALID_PAYLOAD'
    else:
        code = None

    now = now_utc()
    if code is not None:
        if code == 'INVALID_CREDENTIALS' and limiter is not None:
            await limiter.record(db, now=now)
        audit.record_account_event(
            db,
            request_id=request_id,
            event='password_changed',
            source='web',
            actor_role=principal.role,
            actor_id=account.id,
            subject_id=account.id,
            reason_code=code,
            outcome='rejected',
        )
        raise _CommitBeforeRejectError(code, retry_after=retry)

    if account.temporary_password_expires_at is not None and now >= account.temporary_password_expires_at:
        raise _CommitBeforeRejectError('TEMPORARY_PASSWORD_EXPIRED')
    if now >= principal.session.expires_at:
        raise _CommitBeforeRejectError('SESSION_EXPIRED')
    account = await replace_password(db, account.id, hashed=hashed, temporary=False, now=now)
    session = issue_session(db, account, now=now)
    audit.record_account_event(
        db,
        request_id=request_id,
        event='password_changed',
        source='web',
        actor_role=principal.role,
        actor_id=account.id,
        subject_id=account.id,
    )
    return session
