from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.catalog.service import projects
from backend.app.console.schema import AccessibleProject, AdminCounts, ChangeOwnPassword, CurrentUser, LoginResult
from backend.app.system.service import audit
from backend.app.user.service import accounts, passwords
from backend.app.user.service import sessions as user_sessions
from backend.app.user.service.accounts import find_human
from backend.app.user.service.passwords import (
    FailureLimit,
    login_hash,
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
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from uuid import UUID

    from backend.app.console.schema import ChangeTemporaryPassword, Login
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


@dataclass(frozen=True, slots=True)
class LoginSuccess:
    result: LoginResult
    session: IssuedSession


class _CommitBeforeRejectError(ContractFailureError):
    pass


@asynccontextmanager
async def _session_transaction(sessions: SessionFactory) -> AsyncGenerator[AsyncSession]:
    rejection = None
    async with request_transaction(sessions) as db:
        try:
            yield db
        except _CommitBeforeRejectError as exc:
            # Raising inside the transaction would roll back the failure count and audit record.
            rejection = exc
    if rejection is not None:
        raise rejection


async def login_console(body: Login, sessions: SessionFactory, ip: str, event_id: UUID) -> LoginSuccess:
    async with _session_transaction(sessions) as db:
        reservation, hashed = await _begin_login(db, body.email, ip=ip, request_id=event_id)
    # Hashing waits for a slot, so it holds neither a connection nor a lock.
    matched = await verify_password(body.password, hashed)
    async with _session_transaction(sessions) as db:
        return await _finish_login(
            db, body.email, checked_hash=hashed if matched else None, reservation=reservation, request_id=event_id
        )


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
    async with _session_transaction(sessions) as db:
        actor = await user_sessions.recheck_session(db, identity, restricted_ok=True, lock=False)
        _require_password_input(body, restricted=actor.restricted)
        reservation = (
            await _reserve_own_change(db, actor, ip=ip, request_id=event_id)
            if isinstance(body, ChangeOwnPassword)
            else None
        )
    # Hashing waits for a slot, so it holds neither a connection nor a lock.
    code, hashed = None, None
    if isinstance(body, ChangeOwnPassword) and not await verify_password(
        body.current_password, actor.account.password_hash
    ):
        code = 'INVALID_CREDENTIALS'
    elif await verify_password(body.new_password, actor.account.password_hash):
        code = 'INVALID_PAYLOAD'
    else:
        hashed = await passwords.hash_password(body.new_password)
    async with _session_transaction(sessions) as db:
        if reservation is not None and code != 'INVALID_CREDENTIALS':
            await FailureLimit.release(db, reservation)
        try:
            # Replacing a password ends every session, so a live session proves that the checked hash is current.
            principal = await user_sessions.recheck_session(db, identity, restricted_ok=True)
        except ContractFailureError as exc:
            raise _CommitBeforeRejectError(exc.code) from None
        if hashed is None:
            assert code is not None
            raise _reject_change(db, principal, code, request_id=event_id)
        return await _replace_own_password(db, principal, hashed=hashed, request_id=event_id)


def _require_password_input(body: ChangeOwnPassword | ChangeTemporaryPassword, *, restricted: bool) -> None:
    if restricted == isinstance(body, ChangeOwnPassword):
        raise ContractFailureError('INVALID_PAYLOAD')


async def _begin_login(db: AsyncSession, email: str, *, ip: str, request_id: UUID) -> tuple[UUID, str | None]:
    limiter = FailureLimit(email, ip)
    await limiter.lock(db)
    now = now_utc()
    retry = await limiter.retry_after(db, now=now)
    if retry:
        raise _reject_login(db, 'RATE_LIMITED', request_id=request_id, retry_after=retry)
    return await limiter.reserve(db, now=now), login_hash(await find_human(db, email))


async def _finish_login(
    db: AsyncSession, email: str, *, checked_hash: str | None, reservation: UUID, request_id: UUID
) -> LoginSuccess:
    # Avoid a second lookup on either failure path so timing reveals less about whether an email exists.
    if checked_hash is None:
        raise _reject_login(db, 'INVALID_CREDENTIALS', request_id=request_id)
    account = await find_human(db, email, lock=True)
    # The password may have been replaced or used, or the account disabled, while the hash was being checked.
    if account is None or login_hash(account) != checked_hash:
        raise _reject_login(db, 'INVALID_CREDENTIALS', request_id=request_id)
    account_role = await accounts.find_human_role(db, account.id)
    if account_role is None:
        raise _reject_login(db, 'INVALID_CREDENTIALS', request_id=request_id)
    now = now_utc()
    if account.temporary_password_expires_at is not None and now >= account.temporary_password_expires_at:
        raise _reject_login(db, 'TEMPORARY_PASSWORD_EXPIRED', request_id=request_id)

    if account.must_change_password:
        await accounts.consume_temporary_password(db, account.id, now)
    await FailureLimit.release(db, reservation)
    session = issue_session(db, account, now=now)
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


def _reject_login(db: AsyncSession, code: str, *, request_id: UUID, retry_after: int = 0) -> _CommitBeforeRejectError:
    audit.record_account_event(
        db,
        request_id=request_id,
        event='login',
        source='web',
        actor_role=None,
        reason_code=code,
        outcome='rejected',
    )
    return _CommitBeforeRejectError(code, retry_after=retry_after)


async def _reserve_own_change(db: AsyncSession, actor: Principal, *, ip: str, request_id: UUID) -> UUID:
    assert actor.account.email_norm is not None
    limiter = FailureLimit(actor.account.email_norm, ip)
    await limiter.lock(db)
    now = now_utc()
    retry = await limiter.retry_after(db, now=now)
    if retry:
        raise _reject_change(db, actor, 'RATE_LIMITED', request_id=request_id, retry_after=retry)
    return await limiter.reserve(db, now=now)


async def _replace_own_password(
    db: AsyncSession, principal: Principal, *, hashed: str, request_id: UUID
) -> IssuedSession:
    now = now_utc()
    account = await replace_password(db, principal.account.id, hashed=hashed, temporary=False, now=now)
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


def _reject_change(
    db: AsyncSession, principal: Principal, code: str, *, request_id: UUID, retry_after: int = 0
) -> _CommitBeforeRejectError:
    audit.record_account_event(
        db,
        request_id=request_id,
        event='password_changed',
        source='web',
        actor_role=principal.role,
        actor_id=principal.account.id,
        subject_id=principal.account.id,
        reason_code=code,
        outcome='rejected',
    )
    return _CommitBeforeRejectError(code, retry_after=retry_after)
