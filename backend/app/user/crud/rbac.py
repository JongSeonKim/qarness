from typing import TYPE_CHECKING

from sqlalchemy import select

from backend.app.user.model import Permission, Role, RolePermission

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def read_seed_grants(db: AsyncSession) -> tuple[set[str], set[str], set[tuple[str, str]]]:
    roles = set(await db.scalars(select(Role.code)))
    permissions = set(await db.scalars(select(Permission.code)))
    grants = {(role, code) for role, code in await db.execute(select(RolePermission.role, RolePermission.code))}
    return roles, permissions, grants
