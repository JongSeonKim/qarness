"""사람 계정의 프로젝트 할당과 조회 범위."""

from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from backend.app.user.domain.rbac import AccountKind
from backend.app.user.model.access import AccountProject
from backend.app.user.model.account import Account
from backend.common.authorization import project_condition
from backend.common.errors import RequestError

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy import SQLColumnExpression, Select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql.elements import ColumnElement

    from backend.common.authorization import HumanActor


def assigned_projects(account_id: UUID) -> Select[UUID]:
    return select(AccountProject.project_id).where(AccountProject.account_id == account_id)


def visible_projects(actor: HumanActor, project_id: SQLColumnExpression[UUID]) -> ColumnElement[bool]:
    return project_condition(actor, project_id, assigned_projects(actor.account_id))


async def require_human_account(session: AsyncSession, account_id: UUID) -> None:
    account = await session.scalar(
        select(Account.id).where(Account.id == account_id, Account.kind == AccountKind.human)
    )
    if account is None:
        raise RequestError(404, 'ACCOUNT_NOT_FOUND', '계정을 찾을 수 없습니다.')


async def grant_projects(session: AsyncSession, account_id: UUID, project_ids: set[UUID]) -> None:
    if project_ids:
        await session.execute(
            insert(AccountProject)
            .values([{'account_id': account_id, 'project_id': project_id} for project_id in sorted(project_ids)])
            .on_conflict_do_nothing(index_elements=[AccountProject.account_id, AccountProject.project_id])
        )


async def revoke_project(session: AsyncSession, account_id: UUID, project_id: UUID) -> None:
    await session.execute(
        delete(AccountProject).where(AccountProject.account_id == account_id, AccountProject.project_id == project_id)
    )
