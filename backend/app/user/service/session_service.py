"""사람의 로그인과 웹 세션 수명."""

import re

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from typing import TYPE_CHECKING

from sqlalchemy import select, text
from starlette.concurrency import run_in_threadpool

from backend.app.user.domain import credentials
from backend.app.user.domain.jwt_codec import AccessClaims
from backend.app.user.domain.rbac import AccountKind
from backend.app.user.model import Account, WebSession
from backend.app.user.service.rbac_service import grants_for
from backend.common.authorization import HumanActor
from backend.common.errors import RequestError

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from sqlalchemy.sql.elements import ColumnElement

REFRESH_TTL = timedelta(days=7)
_REFRESH_FORMAT = re.compile(r'(0|[1-9][0-9]{0,9})\.[A-Za-z0-9_-]{43}')


@dataclass(frozen=True, slots=True)
class SessionCredentials:
    claims: AccessClaims
    refresh_secret: str = field(repr=False)
    issued_at: datetime
    expires_at: datetime


class SessionRequiredError(RequestError):
    def __init__(self) -> None:
        super().__init__(401, 'SESSION_REQUIRED', '로그인이 필요합니다.')


def require_tab_user(account_id: UUID, tab_users: list[str]) -> None:
    if tab_users != [str(account_id)]:
        raise RequestError(403, 'SESSION_USER_MISMATCH', '요청을 준비한 사용자와 로그인한 사용자가 다릅니다.')


def _digest(secret: str) -> bytes:
    return sha256(secret.encode('ascii')).digest()


def _new_refresh_secret(epoch: int) -> str:
    # epoch를 비밀과 함께 해시해 DB 열을 추가하지 않고 갱신 자격도 현재 epoch에 묶는다.
    return f'{epoch}.{token_urlsafe(32)}'


async def _lock_account(db: AsyncSession, account_id: UUID) -> Account | None:
    return await db.scalar(
        select(Account)
        .where(Account.id == account_id, Account.kind == AccountKind.human, Account.status == 'active')
        .with_for_update()
    )


def _live_sessions(now: datetime) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    return WebSession.revoked_at.is_(None), WebSession.expires_at > now


async def login(
    sessions: async_sessionmaker[AsyncSession], email: str, password: str
) -> tuple[SessionCredentials, HumanActor]:
    normalized = credentials.normalize_email(email)
    async with sessions() as db:
        row = (
            await db.execute(
                select(Account.id, Account.password_hash).where(
                    Account.kind == AccountKind.human, Account.status == 'active', Account.email_norm == normalized
                )
            )
        ).one_or_none()

    stored_hash = row.password_hash if row is not None else None
    verified = await run_in_threadpool(credentials.verify_password, password, stored_hash)
    if not verified or row is None or normalized is None:
        raise RequestError(401, 'INVALID_CREDENTIALS', '이메일 또는 암호가 일치하지 않습니다.')

    async with sessions.begin() as db:
        account = await _lock_account(db, row.id)
        if account is None or account.password_hash != stored_hash or account.email_norm != normalized:
            raise RequestError(401, 'INVALID_CREDENTIALS', '이메일 또는 암호가 일치하지 않습니다.')
        now = datetime.now(UTC)
        web_session = WebSession(account_id=account.id, expires_at=now + REFRESH_TTL)
        secret = _new_refresh_secret(account.session_epoch)
        web_session.digest = _digest(secret)
        db.add(web_session)
        await db.flush()
        roles, permissions = await grants_for(db, account.id)
        claims = AccessClaims(account.id, web_session.id, account.session_epoch)
        actor = HumanActor(account.id, web_session.id, normalized, roles, permissions)
        return SessionCredentials(claims, secret, now, web_session.expires_at), actor


async def refresh(
    sessions: async_sessionmaker[AsyncSession], secret: str | None, tab_users: list[str]
) -> SessionCredentials:
    match = _REFRESH_FORMAT.fullmatch(secret) if secret is not None else None
    if match is None or secret is None:
        raise SessionRequiredError
    digest = _digest(secret)
    async with sessions.begin() as db:
        account_id = await db.scalar(select(WebSession.account_id).where(WebSession.digest == digest))
        if account_id is None:
            raise SessionRequiredError
        account = await _lock_account(db, account_id)
        if account is None or account.session_epoch != int(match[1]):
            raise SessionRequiredError
        now = datetime.now(UTC)
        # 계정 잠금을 기다리던 다른 요청이 회전한 뒤에는 이전 digest로 찾을 수 없다.
        web_session = await db.scalar(
            select(WebSession)
            .where(WebSession.account_id == account_id, WebSession.digest == digest, *_live_sessions(now))
            .with_for_update()
        )
        if web_session is None:
            raise SessionRequiredError
        require_tab_user(account.id, tab_users)
        rotated = _new_refresh_secret(account.session_epoch)
        web_session.digest = _digest(rotated)
        return SessionCredentials(
            AccessClaims(account.id, web_session.id, account.session_epoch), rotated, now, web_session.expires_at
        )


async def logout(sessions: async_sessionmaker[AsyncSession], claims: AccessClaims, tab_users: list[str]) -> None:
    async with sessions.begin() as db:
        account = await _lock_account(db, claims.account_id)
        if account is None or account.session_epoch != claims.epoch:
            raise SessionRequiredError
        now = datetime.now(UTC)
        web_session = await db.scalar(
            select(WebSession)
            .where(WebSession.id == claims.session_id, WebSession.account_id == account.id, *_live_sessions(now))
            .with_for_update()
        )
        if web_session is None:
            raise SessionRequiredError
        require_tab_user(account.id, tab_users)
        web_session.revoked_at = now


async def current_actor(sessions: async_sessionmaker[AsyncSession], claims: AccessClaims) -> HumanActor:
    async with sessions() as db:
        await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        email = await db.scalar(
            select(Account.email_norm)
            .join(WebSession, WebSession.account_id == Account.id)
            .where(
                Account.id == claims.account_id,
                Account.kind == AccountKind.human,
                Account.status == 'active',
                Account.session_epoch == claims.epoch,
                WebSession.id == claims.session_id,
                *_live_sessions(datetime.now(UTC)),
            )
        )
        if email is None:
            raise SessionRequiredError
        roles, permissions = await grants_for(db, claims.account_id)
        return HumanActor(claims.account_id, claims.session_id, email, roles, permissions)
