from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.catalog.service import active_project_summaries, active_projects_exist
from backend.app.console.schema import AccessibleProject, AdminCounts, CurrentUser, LoginResult, TemporaryPassword
from backend.app.system.service import audit, record_account_event
from backend.app.user.service import accounts
from backend.app.user.service.accounts import (
    AccountEmailInUseError,
    count_active_admins,
    create_temporary_user,
    find_human,
    is_web_account,
    reset_temporary,
)
from backend.app.user.service.passwords import (
    TEMPORARY_TTL,
    FailureLimit,
    replace_password,
    verify_password,
)
from backend.app.user.service.sessions import (
    IssuedSession,
    Principal,
    assigned_projects,
    effective_permissions,
    issue_session,
    now_utc,
)
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema import Login
    from backend.app.user.service.accounts import LockedAccounts
    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class LoginSuccess:
    result: LoginResult
    session: IssuedSession


async def login(
    db: AsyncSession, credentials: Login, *, ip: str, request_id: UUID
) -> LoginSuccess | ContractFailureError:
    limiter = FailureLimit(credentials.email, ip)
    await limiter.lock(db)
    now = now_utc()
    retry = await limiter.retry_after(db, now=now)
    if retry:
        record_account_event(
            db, request_id=request_id, event='login', source='web', reason_code='RATE_LIMITED', outcome='rejected'
        )
        return ContractFailureError('RATE_LIMITED', retry_after=retry)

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
        record_account_event(
            db, request_id=request_id, event='login', source='web', actor_id=account.id, subject_id=account.id
        )
        return LoginSuccess(LoginResult(user_id=account.id, must_change_password=account.must_change_password), session)

    await limiter.record(db, now=now)
    record_account_event(db, request_id=request_id, event='login', source='web', reason_code=code, outcome='rejected')
    return ContractFailureError(code)


async def current_user(db: AsyncSession, principal: Principal) -> CurrentUser:
    account = principal.account
    assert account.email_norm is not None
    admin = principal.role == 'admin'
    projects = [] if admin else await active_project_summaries(db, await assigned_projects(db, account.id))
    return CurrentUser(
        id=account.id,
        email=account.email_norm,
        role=principal.role,
        is_admin=admin,
        all_projects_access=admin,
        accessible_projects=[
            AccessibleProject(id=project_id, key=key, name=name) for project_id, key, name in projects
        ],
        admin_counts=AdminCounts(active_admin_count=await count_active_admins(db)) if admin else None,
    )


async def require_user_manager(db: AsyncSession, principal: Principal) -> None:
    if principal.role != 'admin' or 'console.user.manage' not in await effective_permissions(db, principal):
        raise ContractFailureError('FORBIDDEN')


async def create_user(
    db: AsyncSession,
    *,
    email: str,
    projects: list[UUID],
    temporary: str,
    hashed: str,
    actor_id: UUID,
    request_id: UUID,
) -> TemporaryPassword:
    if not await active_projects_exist(db, projects):
        raise ContractFailureError('NOT_FOUND')
    if await find_human(db, email) is not None:
        raise ContractFailureError('EMAIL_IN_USE')
    now = now_utc()
    try:
        user_id = await create_temporary_user(db, email=email, hashed=hashed, projects=projects, now=now)
    except AccountEmailInUseError:
        raise ContractFailureError('EMAIL_IN_USE') from None
    record_account_event(
        db, request_id=request_id, event='user_created', source='s13', actor_id=actor_id, subject_id=user_id
    )
    audit.record_project_assignments(
        db, request_id=request_id, actor_id=actor_id, subject_id=user_id, project_ids=projects
    )
    return TemporaryPassword(user_id=user_id, temporary_password=temporary, expires_at=now + TEMPORARY_TTL, version=1)


async def reissue_password(
    db: AsyncSession,
    target_id: UUID,
    targets: LockedAccounts,
    *,
    actor_id: UUID,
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
    record_account_event(
        db, request_id=request_id, event='password_reset_admin', source='s13', actor_id=actor_id, subject_id=target_id
    )
    return TemporaryPassword(
        user_id=target_id, temporary_password=temporary, expires_at=now + TEMPORARY_TTL, version=new_version
    )


async def change_password(
    db: AsyncSession,
    principal: Principal,
    *,
    current_password: str | None,
    new_password: str,
    hashed: str,
    limiter: FailureLimit | None,
    request_id: UUID,
) -> IssuedSession | ContractFailureError:
    account = principal.account
    now = now_utc()
    code = None
    retry = 0
    if limiter is not None:
        retry = await limiter.retry_after(db, now=now)
        if retry:
            code = 'RATE_LIMITED'
        elif not await verify_password(current_password or '', account.password_hash):
            code = 'INVALID_CREDENTIALS'
            await limiter.record(db, now=now_utc())

    if code is None and await verify_password(new_password, account.password_hash):
        code = 'INVALID_PAYLOAD'

    if code is not None:
        record_account_event(
            db,
            request_id=request_id,
            event='password_changed',
            source='web',
            actor_id=account.id,
            subject_id=account.id,
            reason_code=code,
            outcome='rejected',
        )
        return ContractFailureError(code, retry_after=retry)

    now = now_utc()
    if account.temporary_password_expires_at is not None and now >= account.temporary_password_expires_at:
        return ContractFailureError('TEMPORARY_PASSWORD_EXPIRED')
    if now >= principal.session.expires_at:
        return ContractFailureError('SESSION_EXPIRED')
    account = await replace_password(db, account.id, hashed=hashed, temporary=False, now=now)
    session = issue_session(db, account, now=now)
    record_account_event(
        db, request_id=request_id, event='password_changed', source='web', actor_id=account.id, subject_id=account.id
    )
    return session
