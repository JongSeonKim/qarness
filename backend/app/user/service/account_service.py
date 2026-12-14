from typing import TYPE_CHECKING

from sqlalchemy import func, select

from backend.app.user.domain.rbac import AccountKind, RoleCode
from backend.app.user.model import Account, AccountRole, Role
from backend.common.errors import RequestError

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


async def count(session: AsyncSession) -> int:
    """모든 종류의 계정 수."""
    return await session.scalar(select(func.count()).select_from(Account)) or 0


async def create_initial_admin(session: AsyncSession, *, email: str, password_hash: str) -> UUID:
    """설치 행을 잠그고 계정이 0건임을 확인한 트랜잭션에 사람 관리자와 역할을 추가한다."""
    account = Account(kind='human', email_norm=email, password_hash=password_hash)
    session.add(account)
    await session.flush()
    session.add(AccountRole(account_id=account.id, role_code=RoleCode.admin))
    return account.id


async def set_human_access(
    session: AsyncSession, account_id: UUID, *, admin: bool | None = None, active: bool | None = None
) -> None:
    """관리자 역할과 계정 상태를 같은 잠금 아래에서 변경한다."""
    # 관리자 자격을 바꾸는 작업은 이 역할 행에서 직렬화한다.
    await session.execute(select(Role.code).where(Role.code == RoleCode.admin).with_for_update(key_share=True))
    account = await session.scalar(
        select(Account).where(Account.id == account_id, Account.kind == AccountKind.human).with_for_update()
    )
    if account is None:
        raise RequestError(404, 'ACCOUNT_NOT_FOUND', '계정을 찾을 수 없습니다.')

    admin_role = await session.get(AccountRole, (account_id, RoleCode.admin))
    if account.status == 'active' and admin_role is not None and (admin is False or active is False):
        another = (
            select(AccountRole.account_id)
            .join(Account, Account.id == AccountRole.account_id)
            .where(
                AccountRole.role_code == RoleCode.admin,
                Account.id != account_id,
                Account.kind == AccountKind.human,
                Account.status == 'active',
            )
        )
        if not await session.scalar(select(another.exists())):
            raise RequestError(409, 'LAST_ACTIVE_ADMIN', '활성 관리자가 한 명 이상 필요합니다.')

    if admin is True and admin_role is None:
        session.add(AccountRole(account_id=account_id, role_code=RoleCode.admin))
    if admin is False and admin_role is not None:
        await session.delete(admin_role)
    if active is False and account.status == 'active':
        account.status = 'disabled'
        account.session_epoch += 1
    if active is True:
        account.status = 'active'
    await session.flush()
