from uuid import UUID  # ruff:ignore[typing-only-standard-library-import] - inferred ORM types need runtime lookup

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Account(Base):
    __tablename__ = 'account'
    __table_args__ = (
        CheckConstraint("kind IN ('human', 'daemon', 'author')", name='ck_account_kind'),
        CheckConstraint("status IN ('active', 'disabled')", name='ck_account_status'),
        CheckConstraint(
            "(kind = 'human' AND owner_id IS NULL AND email_norm IS NOT NULL AND password_hash IS NOT NULL)"
            " OR (kind <> 'human' AND owner_id IS NOT NULL AND email_norm IS NULL AND password_hash IS NULL)",
            name='ck_account_credentials',
        ),
        CheckConstraint('session_epoch >= 1', name='ck_account_session_epoch'),
        UniqueConstraint('owner_id', 'kind'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
    email_norm: Mapped[str | None] = mapped_column(Text, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    must_change_password: Mapped[bool] = mapped_column(Boolean, server_default='false')
    session_epoch: Mapped[int] = mapped_column(server_default='1')


class Role(Base):
    __tablename__ = 'role'

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class Permission(Base):
    __tablename__ = 'permission'

    code: Mapped[str] = mapped_column(Text, primary_key=True)


class RolePermission(Base):
    __tablename__ = 'role_permission'

    role: Mapped[str] = mapped_column(ForeignKey('role.code'), primary_key=True)
    code: Mapped[str] = mapped_column(ForeignKey('permission.code'), primary_key=True)


class AccountRole(Base):
    __tablename__ = 'account_role'

    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    role: Mapped[str] = mapped_column(ForeignKey('role.code'), primary_key=True)


class AccountPermission(Base):
    __tablename__ = 'account_permission'
    __table_args__ = (CheckConstraint("effect IN ('allow', 'deny')", name='ck_account_permission_effect'),)

    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    code: Mapped[str] = mapped_column(ForeignKey('permission.code'), primary_key=True)
    effect: Mapped[str] = mapped_column(Text)


class AgentProfile(Base):
    __tablename__ = 'agent_profile'
    __table_args__ = (
        CheckConstraint('revision >= 0', name='ck_agent_profile_revision'),
        UniqueConstraint('owner_id', 'kind'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(server_default='0')
    model: Mapped[str | None] = mapped_column(Text)
