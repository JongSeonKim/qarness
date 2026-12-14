from uuid import UUID

from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.common.model import MappedBase


class Role(MappedBase):
    __tablename__ = 'role'

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class Permission(MappedBase):
    __tablename__ = 'permission'

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class RolePermission(MappedBase):
    __tablename__ = 'role_permission'

    role_code: Mapped[str] = mapped_column(ForeignKey('role.code'), primary_key=True)
    permission_code: Mapped[str] = mapped_column(ForeignKey('permission.code'), primary_key=True)


class AccountRole(MappedBase):
    __tablename__ = 'account_role'

    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    role_code: Mapped[str] = mapped_column(ForeignKey('role.code'), primary_key=True)


class AccountPermission(MappedBase):
    """계정별 개별 허용(`allow`)과 거부(`deny`). 실제 권한은 (역할 허용 ∪ 개별 허용) − 개별 거부다."""

    __tablename__ = 'account_permission'

    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    code: Mapped[str] = mapped_column(ForeignKey('permission.code'), primary_key=True)
    effect: Mapped[str] = mapped_column(Text)
