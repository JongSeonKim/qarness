from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

import jwt

from sqlalchemy import select, update

from backend.app.user.model import Account, AccountPermission, AccountProject, AccountRole, RolePermission, WebSession
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

type WebRole = Literal['admin', 'user']


@dataclass(frozen=True, slots=True)
class IssuedSession:
    token: str = field(repr=False)
    max_age: int


@dataclass(frozen=True, slots=True)
class Principal:
    account: Account
    session: WebSession
    role: WebRole

    @property
    def restricted(self) -> bool:
        return self.session.scope == 'password_change'


def _issuer() -> str:
    return f'qarness-web:{settings.INSTANCE_ID}'


def _digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def issue_session(db: AsyncSession, account: Account, *, now: datetime) -> IssuedSession:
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
    db.add(
        WebSession(
            id=session_id,
            account_id=account.id,
            digest=_digest(token),
            epoch=account.session_epoch,
            scope=scope,
            expires_at=expires_at,
        )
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
    if lock:
        await db.execute(
            select(Account.id)
            .join(WebSession, WebSession.account_id == Account.id)
            .where(WebSession.id == session_id, WebSession.digest == _digest(token))
            .with_for_update(of=Account)
        )
    query = (
        select(Account, WebSession, AccountRole.role)
        .join(WebSession, WebSession.account_id == Account.id)
        .join(AccountRole, AccountRole.account_id == Account.id)
        .where(
            WebSession.id == session_id,
            WebSession.digest == _digest(token),
            WebSession.revoked_at.is_(None),
            WebSession.epoch == Account.session_epoch,
            Account.kind == 'human',
            Account.status == 'active',
            AccountRole.role.in_(('admin', 'user')),
        )
        .order_by(AccountRole.role)
        .limit(1)
    )
    row = (await db.execute(query.execution_options(populate_existing=True))).first()
    if row is None:
        return None
    account, session, role = row
    if account.must_change_password != (session.scope == 'password_change'):
        return None
    return Principal(account, session, 'admin' if role == 'admin' else 'user')


async def effective_permissions(db: AsyncSession, principal: Principal) -> set[str]:
    inherited = set(await db.scalars(select(RolePermission.code).where(RolePermission.role == principal.role)))
    rows = await db.execute(
        select(AccountPermission.code, AccountPermission.effect).where(
            AccountPermission.account_id == principal.account.id
        )
    )
    overrides = dict(rows.all())
    return (inherited | {code for code, effect in overrides.items() if effect == 'allow'}) - {
        code for code, effect in overrides.items() if effect == 'deny'
    }


async def assigned_projects(db: AsyncSession, account_id: UUID) -> list[UUID]:
    return list(
        await db.scalars(
            select(AccountProject.project_id)
            .where(AccountProject.account_id == account_id)
            .order_by(AccountProject.project_id)
        )
    )


async def end_sessions(db: AsyncSession, account: Account, *, now: datetime) -> None:
    account.session_epoch += 1
    await db.execute(
        update(WebSession)
        .where(WebSession.account_id == account.id, WebSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def now_utc() -> datetime:
    return datetime.now(UTC)


async def revoke_session(db: AsyncSession, session_id: UUID, *, now: datetime) -> None:
    await db.execute(
        update(WebSession).where(WebSession.id == session_id, WebSession.revoked_at.is_(None)).values(revoked_at=now)
    )
