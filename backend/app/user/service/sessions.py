from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import jwt

from backend.app.user import model as user_model
from backend.app.user.crud import accounts as accounts_crud
from backend.app.user.crud import rbac as rbac_crud
from backend.app.user.crud import sessions as sessions_crud
from backend.app.user.domain.accounts import SessionIdentity as SessionIdentity
from backend.app.user.domain.accounts import SessionState
from backend.app.user.domain.accounts import WebRole as WebRole
from backend.app.user.service import accounts
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings

if TYPE_CHECKING:
    from backend.app.user.domain.accounts import AccountState
    from backend.database import AsyncSession


# A commit writing any of these may end a session or take a project away.
ACCESS_TABLES = frozenset(
    model.__tablename__
    for model in (
        user_model.Account,
        user_model.AccountPermission,
        user_model.AccountProject,
        user_model.AccountRole,
        user_model.RolePermission,
        user_model.WebSession,
    )
)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    token: str = field(repr=False)
    max_age: int


@dataclass(frozen=True, slots=True)
class LiveSession:
    """A session that may still be served, and the projects it may read."""

    account_id: UUID
    reads_qa: bool
    projects: frozenset[UUID] | None

    def reads(self, project_id: UUID) -> bool:
        return self.reads_qa and (self.projects is None or project_id in self.projects)


@dataclass(frozen=True, slots=True)
class Principal:
    account: AccountState
    session: SessionState
    role: WebRole

    @property
    def restricted(self) -> bool:
        return self.session.scope == 'password_change'

    @property
    def identity(self) -> SessionIdentity:
        return SessionIdentity(self.account.id, self.session.id)


def _issuer() -> str:
    return f'qarness-web:{settings.INSTANCE_ID}'


def _digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def issue_session(db: AsyncSession, account: AccountState | user_model.Account, *, now: datetime) -> IssuedSession:
    session_id = uuid4()
    expires_at = now + timedelta(days=settings.JWT_SESSION_MAX_DAYS)
    if account.temporary_password_expires_at is not None:
        expires_at = min(now + timedelta(minutes=10), account.temporary_password_expires_at)
    try:
        settings.validate_signing_keys()
    except ValueError:
        raise ContractFailureError('UNAVAILABLE') from None
    key = settings.JWT_SIGNING_KEY
    assert key is not None
    token = jwt.encode(
        {'iss': _issuer(), 'aud': 'qarness-web-console', 'exp': expires_at, 'jti': str(session_id)},
        key.get_secret_value(),
        algorithm='HS256',
    )
    scope = 'password_change' if account.must_change_password else 'full'
    sessions_crud.insert_session(
        db,
        user_model.WebSession(
            id=session_id,
            account_id=account.id,
            digest=_digest(token),
            epoch=account.session_epoch,
            scope=scope,
            expires_at=expires_at,
        ),
    )
    return IssuedSession(token, max_age=-(-(expires_at - now) // timedelta(seconds=1)))


def _decode_session_id(token: str) -> UUID | None:
    for key in (settings.JWT_SIGNING_KEY, settings.JWT_PREVIOUS_SIGNING_KEY):
        if key is None:
            continue
        try:
            payload = jwt.decode(
                token,
                key.get_secret_value(),
                algorithms=['HS256'],
                issuer=_issuer(),
                audience='qarness-web-console',
                # The persisted expiry distinguishes an expired temporary password from an expired session.
                options={'verify_exp': False, 'require': ['exp', 'jti']},
            )
            return UUID(payload['jti'])
        except jwt.PyJWTError, ValueError, TypeError:
            continue
    return None


async def authenticate(db: AsyncSession, token: str | None, *, restricted_ok: bool = False) -> Principal:
    if not token or len(token) > 4096 or (session_id := _decode_session_id(token)) is None:
        raise ContractFailureError('SESSION_EXPIRED')
    row = await sessions_crud.find_session_account(db, session_id, _digest(token))
    return _active_principal(row, now=now_utc(), restricted_ok=restricted_ok)


async def recheck_session(
    db: AsyncSession, identity: SessionIdentity, *, restricted_ok: bool = False, lock: bool = True
) -> Principal:
    if lock:
        await accounts.lock_accounts(db, [identity.account_id])
    row = await sessions_crud.reload_session_account(db, identity.account_id, identity.session_id)
    return _active_principal(row, now=now_utc(), restricted_ok=restricted_ok)


def _active_principal(
    row: tuple[user_model.Account, user_model.WebSession, str] | None, *, now: datetime, restricted_ok: bool
) -> Principal:
    if row is None:
        raise ContractFailureError('SESSION_EXPIRED')
    account, session, role = row
    restricted = session.scope == 'password_change'
    if account.must_change_password != restricted:
        raise ContractFailureError('SESSION_EXPIRED')
    temporary_expiry = account.temporary_password_expires_at
    if restricted_ok and temporary_expiry is not None and now >= temporary_expiry:
        raise ContractFailureError('TEMPORARY_PASSWORD_EXPIRED')
    if now >= session.expires_at:
        raise ContractFailureError('SESSION_EXPIRED')
    if restricted and not restricted_ok:
        raise ContractFailureError('PASSWORD_CHANGE_REQUIRED')
    return Principal(
        accounts.account_state(account),
        SessionState(session.id, session.expires_at, session.scope),
        'admin' if role == 'admin' else 'user',
    )


_READ_PERMISSIONS = 'user.read_permissions'


async def require_permission(
    db: AsyncSession, actor: Principal, *codes: str, admin: bool = False, read_snapshot: bool = False
) -> None:
    if admin and actor.role != 'admin':
        raise ContractFailureError('FORBIDDEN')
    permissions = await account_permissions(db, actor.account.id, actor.role)
    if not permissions.issuperset(codes):
        raise ContractFailureError('FORBIDDEN')
    if read_snapshot:
        # Only the read dependency shares its check with the screen it authorized.
        db.info[_READ_PERMISSIONS] = (db.get_transaction(), actor, permissions)


async def effective_permissions(db: AsyncSession, principal: Principal) -> set[str]:
    if cached := db.info.get(_READ_PERMISSIONS):
        transaction, actor, permissions = cached
        if actor is principal and transaction is not None and transaction is db.get_transaction():
            return set(permissions)
    return await account_permissions(db, principal.account.id, principal.role)


async def account_permissions(db: AsyncSession, account_id: UUID, role: str) -> set[str]:
    effects = await rbac_crud.permission_effects(db, account_id, role)
    return {code for code, effect in effects if effect == 'allow'} - {
        code for code, effect in effects if effect == 'deny'
    }


async def end_sessions(db: AsyncSession, account_id: UUID, *, now: datetime) -> None:
    (await accounts_crud.read_account(db, account_id)).session_epoch += 1
    await sessions_crud.revoke_account_sessions(db, account_id, now=now)


async def assigned_projects(db: AsyncSession, account_id: UUID) -> list[UUID]:
    return await rbac_crud.assigned_projects(db, account_id)


async def revoke_session(db: AsyncSession, session_id: UUID, *, now: datetime) -> None:
    await sessions_crud.revoke_session(db, session_id, now=now)


def now_utc() -> datetime:
    return datetime.now(UTC)


async def project_scope(db: AsyncSession, actor: Principal) -> list[UUID] | None:
    return await account_project_scope(db, actor.account.id, actor.role)


async def account_project_scope(db: AsyncSession, account_id: UUID, role: str) -> list[UUID] | None:
    return None if role == 'admin' else await assigned_projects(db, account_id)


async def authorized_project_scope(db: AsyncSession, actor: Principal, project_id: UUID) -> list[UUID] | None:
    scope = await project_scope(db, actor)
    if scope is not None and project_id not in scope:
        raise ContractFailureError('NOT_FOUND')
    return scope


async def live_sessions(db: AsyncSession, session_ids: list[UUID]) -> dict[UUID, LiveSession]:
    """Check many sessions with one query. A session that is absent from the result has ended."""
    rows = await sessions_crud.read_live_sessions(db, session_ids, permission='console.qa.read', now=now_utc())
    found: dict[UUID, LiveSession] = {}
    for session_id, account_id, role, reads_qa, projects in rows:
        # The first row of a session is its strongest role, as at sign-in.
        found.setdefault(
            session_id, LiveSession(account_id, reads_qa, None if role == 'admin' else frozenset(projects))
        )
    return found
