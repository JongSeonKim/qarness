"""초대 행을 관리한다. 가입·취소 트랜잭션과 감사는 콘솔에서 조립한다."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.user.domain.invite import InviteState, invite_state, new_invite_token, token_digest
from backend.app.user.domain.rbac import AccountKind, RoleCode
from backend.app.user.model import Account, AccountRole
from backend.app.user.model.access import Invite, InviteProject
from backend.common.errors import RequestError
from backend.common.model import utc_now

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

_UNAVAILABLE = {
    InviteState.expired: ('INVITE_EXPIRED', '초대 링크의 유효 기간이 지났습니다. 관리자에게 새 링크를 요청하세요.'),
    InviteState.used: ('INVITE_USED', '이미 사용한 초대 링크입니다. 가입한 계정으로 로그인하세요.'),
    InviteState.cancelled: ('INVITE_CANCELLED', '관리자가 이 초대를 취소했습니다. 관리자에게 새 링크를 요청하세요.'),
}


@dataclass(frozen=True, slots=True)
class InviteSummary:
    id: UUID
    email: str
    expires_at: datetime
    state: InviteState


def _state(invite: Invite, now: datetime) -> InviteState:
    return invite_state(now, invite.expires_at, invite.consumed_at, invite.revoked_at)


def _summary(invite: Invite, now: datetime) -> InviteSummary:
    return InviteSummary(invite.id, invite.email_norm, invite.expires_at, _state(invite, now))


def _require_invite(invite: Invite | None) -> Invite:
    if invite is None:
        raise RequestError(
            404, 'INVITE_NOT_FOUND', '유효한 초대 링크를 확인할 수 없습니다. 관리자에게 링크를 다시 요청하세요.'
        )
    return invite


def _require_valid(invite: Invite, now: datetime) -> None:
    conflict = _UNAVAILABLE.get(_state(invite, now))
    if conflict is not None:
        raise RequestError(409, *conflict)


async def create(
    session: AsyncSession, email: str, expires_in_days: int, project_ids: set[UUID]
) -> tuple[InviteSummary, str]:
    token = new_invite_token()
    now = utc_now()
    invite = Invite(email_norm=email, digest=token_digest(token), expires_at=now + timedelta(days=expires_in_days))
    session.add(invite)
    await session.flush()
    session.add_all([InviteProject(invite_id=invite.id, project_id=project_id) for project_id in project_ids])
    return _summary(invite, now), token


async def list_invites(session: AsyncSession) -> list[InviteSummary]:
    rows = await session.scalars(select(Invite).order_by(Invite.expires_at.desc(), Invite.id))
    now = utc_now()
    return [_summary(invite, now) for invite in rows]


async def by_token(session: AsyncSession, token: str, *, lock: bool = False) -> Invite:
    query = select(Invite).where(Invite.digest == token_digest(token))
    if lock:
        query = query.with_for_update()
    return _require_invite(await session.scalar(query))


async def inspect(session: AsyncSession, token: str) -> tuple[InviteState, str | None]:
    invite = await by_token(session, token)
    state = _state(invite, utc_now())
    return state, invite.email_norm if state == InviteState.valid else None


async def cancel(session: AsyncSession, invite_id: UUID) -> None:
    invite = _require_invite(await session.scalar(select(Invite).where(Invite.id == invite_id).with_for_update()))
    now = utc_now()
    _require_valid(invite, now)
    invite.revoked_at = now


async def project_ids(session: AsyncSession, invite_id: UUID) -> set[UUID]:
    return set(await session.scalars(select(InviteProject.project_id).where(InviteProject.invite_id == invite_id)))


async def accept(session: AsyncSession, invite: Invite, password_hash: str) -> UUID:
    now = utc_now()
    _require_valid(invite, now)
    account_id = await session.scalar(
        insert(Account)
        .values(kind=AccountKind.human, email_norm=invite.email_norm, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[Account.email_norm])
        .returning(Account.id)
    )
    if account_id is None:
        raise RequestError(409, 'EMAIL_TAKEN', '이미 등록된 이메일입니다.')
    session.add(AccountRole(account_id=account_id, role_code=RoleCode.user))
    invite.consumed_at = now
    return account_id
