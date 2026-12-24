from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import] - inferred ORM types need runtime lookup

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class Account(Base):
    __tablename__ = 'account'
    __table_args__ = (
        CheckConstraint("kind IN ('human', 'daemon', 'author')", name='ck_account_kind'),
        CheckConstraint(
            "(kind = 'author' AND status IS NULL)"
            " OR (kind <> 'author' AND status IS NOT NULL AND status IN ('active', 'disabled'))",
            name='ck_account_status',
        ),
        CheckConstraint(
            "(kind = 'human' AND owner_id IS NULL AND email_norm IS NOT NULL AND password_hash IS NOT NULL)"
            " OR (kind <> 'human' AND owner_id IS NOT NULL AND email_norm IS NULL AND password_hash IS NULL)",
            name='ck_account_credentials',
        ),
        CheckConstraint(
            'must_change_password = (temporary_password_expires_at IS NOT NULL) AND '
            '(temporary_password_used_at IS NULL OR temporary_password_expires_at IS NOT NULL)',
            name='ck_account_temporary_password',
        ),
        CheckConstraint('session_epoch >= 1', name='ck_account_session_epoch'),
        UniqueConstraint('owner_id', 'kind'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
    email_norm: Mapped[str | None] = mapped_column(Text, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    must_change_password: Mapped[bool] = mapped_column(Boolean, server_default='false')
    temporary_password_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    temporary_password_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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
        CheckConstraint("kind IN ('tc_default', 'review_default', 'custom')", name='ck_agent_profile_kind'),
        CheckConstraint('revision >= 0', name='ck_agent_profile_revision'),
        CheckConstraint(
            "(revision = 0 AND kind <> 'custom' AND provider IS NULL AND model IS NULL AND effort IS NULL)"
            ' OR (revision >= 1 AND provider IS NOT NULL AND model IS NOT NULL)',
            name='ck_agent_profile_value',
        ),
        CheckConstraint("provider IN ('claude', 'codex')", name='ck_agent_profile_provider'),
        CheckConstraint("effort IN ('low', 'medium', 'high', 'xhigh')", name='ck_agent_profile_effort'),
        CheckConstraint("kind <> 'custom' OR name_key IS NOT NULL", name='ck_agent_profile_name_key'),
        CheckConstraint("kind = 'custom' OR archived_at IS NULL", name='ck_agent_profile_builtin_kept'),
        Index('uq_agent_profile_builtin', 'owner_id', 'kind', unique=True, postgresql_where=text("kind <> 'custom'")),
        Index(
            'uq_agent_profile_custom_name',
            'owner_id',
            'name_key',
            unique=True,
            postgresql_where=text("kind = 'custom' AND archived_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    name_key: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(server_default='0')
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    effort: Mapped[str | None] = mapped_column(Text)
    memo: Mapped[str] = mapped_column(Text, server_default='')
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccountProject(Base):
    __tablename__ = 'account_project'

    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey('project.id', ondelete='CASCADE'), primary_key=True, index=True)


class WebSession(Base):
    __tablename__ = 'session'
    __table_args__ = (
        CheckConstraint("scope IN ('full', 'password_change')", name='ck_session_scope'),
        CheckConstraint('epoch >= 1', name='ck_session_epoch'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    account_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), index=True)
    digest: Mapped[str] = mapped_column(Text, unique=True)
    epoch: Mapped[int]
    scope: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginFailure(Base):
    __tablename__ = 'login_failure'
    __table_args__ = (
        Index('ix_login_failure_email_at', 'email_key', 'at'),
        Index('ix_login_failure_ip_at', 'ip_key', 'at'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    email_key: Mapped[str] = mapped_column(Text)
    ip_key: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
