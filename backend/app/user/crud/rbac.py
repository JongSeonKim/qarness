from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.user.model import AccountPermission, AccountProject, Permission, Role, RolePermission

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def read_seed_grants(db: AsyncSession) -> tuple[set[str], set[str], set[tuple[str, str]]]:
    roles = set(await db.scalars(select(Role.code)))
    permissions = set(await db.scalars(select(Permission.code)))
    grants = {(role, code) for role, code in await db.execute(select(RolePermission.role, RolePermission.code))}
    return roles, permissions, grants


async def permissions_for_role(db: AsyncSession, role: str) -> set[str]:
    return set(await db.scalars(select(RolePermission.code).where(RolePermission.role == role)))


async def permission_overrides(db: AsyncSession, account_id: UUID) -> dict[str, str]:
    rows = await db.execute(
        select(AccountPermission.code, AccountPermission.effect).where(AccountPermission.account_id == account_id)
    )
    return dict(rows.all())


async def assigned_projects(db: AsyncSession, account_id: UUID) -> list[UUID]:
    return list(
        await db.scalars(
            select(AccountProject.project_id)
            .where(AccountProject.account_id == account_id)
            .order_by(AccountProject.project_id)
        )
    )
