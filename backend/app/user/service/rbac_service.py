"""역할·권한 시드의 멱등 적재와 존재 확인."""

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.app.user.domain.rbac import ROLE_PERMISSIONS, PermissionCode, RoleCode
from backend.app.user.model import Permission, Role, RolePermission

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_PAIRS = frozenset((role.value, permission.value) for role, codes in ROLE_PERMISSIONS.items() for permission in codes)


async def seed(session: AsyncSession) -> None:
    """빠진 역할, 권한, 연결만 넣는다. 이미 있는 행은 건드리지 않는다."""
    await session.execute(insert(Role).on_conflict_do_nothing(), [{'code': code.value} for code in RoleCode])
    await session.execute(
        insert(Permission).on_conflict_do_nothing(), [{'code': code.value} for code in PermissionCode]
    )
    await session.execute(
        insert(RolePermission).on_conflict_do_nothing(),
        [{'role_code': role, 'permission_code': permission} for role, permission in sorted(_PAIRS)],
    )


async def seed_present(session: AsyncSession) -> bool:
    """시드한 역할, 권한, 연결이 모두 있는지 본다."""
    roles = set((await session.scalars(select(Role.code))).all())
    permissions = set((await session.scalars(select(Permission.code))).all())
    pairs = {
        tuple(row) for row in await session.execute(select(RolePermission.role_code, RolePermission.permission_code))
    }
    return (
        {code.value for code in RoleCode} <= roles
        and {code.value for code in PermissionCode} <= permissions
        and pairs >= _PAIRS
    )
