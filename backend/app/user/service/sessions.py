from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

import jwt

from backend.app.user import model as user_model
from backend.app.user.crud import accounts as accounts_crud
from backend.app.user.crud import rbac as rbac_crud
from backend.app.user.crud import sessions as sessions_crud
from backend.app.user.domain.accounts import SessionState
from backend.app.user.service import accounts
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings

if TYPE_CHECKING:
    from backend.app.user.domain.accounts import AccountState
    from backend.database import AsyncSession

type WebRole = Literal['admin', 'user']


@dataclass(frozen=True, slots=True)
class IssuedSession:
    token: str = field(repr=False)
    max_age: int


@dataclass(frozen=True, slots=True)
class Principal:
    account: AccountState
    session: SessionState
    role: WebRole

    @property
    def restricted(self) -> bool:
        return self.session.scope == 'password_change'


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


async def find_principal(db: AsyncSession, token: str, *, lock: bool = False) -> Principal | None:
    session_id = _decode_session_id(token)
    if session_id is None:
        return None
    digest = _digest(token)
    if lock:
        await sessions_crud.lock_session_account(db, session_id, digest)
    row = await sessions_crud.find_session_account(db, session_id, digest)
    if row is None:
        return None
    account, session, role = row
    if account.must_change_password != (session.scope == 'password_change'):
        return None
    return Principal(
        accounts.account_state(account),
        SessionState(session.id, session.expires_at, session.scope),
        'admin' if role == 'admin' else 'user',
    )


async def effective_permissions(db: AsyncSession, principal: Principal) -> set[str]:
    inherited = await rbac_crud.permissions_for_role(db, principal.role)
    overrides = await rbac_crud.permission_overrides(db, principal.account.id)
    return (inherited | {code for code, effect in overrides.items() if effect == 'allow'}) - {
        code for code, effect in overrides.items() if effect == 'deny'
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
