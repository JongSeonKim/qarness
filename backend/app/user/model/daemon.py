from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import] - inferred ORM types need runtime lookup

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class DaemonOwner(Base):
    __tablename__ = 'daemon_owner'
    __table_args__ = (
        CheckConstraint('last_epoch >= 0', name='ck_daemon_owner_last_epoch'),
        CheckConstraint('view_version >= 1', name='ck_daemon_owner_view_version'),
        CheckConstraint('octet_length(view_digest) = 32', name='ck_daemon_owner_view_digest_length'),
        CheckConstraint(
            "announced_connection IN ('none', 'connected', 'unconfirmed', 'offline', 'update_required', "
            "'reconnect_required', 'disconnected')",
            name='ck_daemon_owner_announced_connection',
        ),
        CheckConstraint(
            "announced_connection <> 'none' OR announced_session_id IS NULL",
            name='ck_daemon_owner_announced_session',
        ),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    last_epoch: Mapped[int] = mapped_column(Integer, server_default='0')
    view_version: Mapped[int] = mapped_column(Integer, server_default='1')
    setup_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the owner could see when the last change was recorded, so that a change is recorded once.
    view_digest: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    # The earliest time the view can change without a new report.
    view_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The connection and session last signalled to the owner's runs.
    announced_connection: Mapped[str] = mapped_column(Text, server_default='none')
    announced_session_id: Mapped[str | None] = mapped_column(Text)


class DaemonPairing(Base):
    __tablename__ = 'daemon_pairing'
    __table_args__ = (
        CheckConstraint("intent IN ('register', 'replace', 'resume')", name='ck_daemon_pairing_intent'),
        CheckConstraint("login_method IN ('browser', 'device_code')", name='ck_daemon_pairing_login_method'),
        CheckConstraint(
            "state IN ('prepared', 'bound', 'approved', 'completed', 'canceled', 'failed')",
            name='ck_daemon_pairing_state',
        ),
        CheckConstraint(
            "(state = 'failed' AND fail_reason IN ('expired', 'changed'))"
            " OR (state <> 'failed' AND fail_reason IS NULL)",
            name='ck_daemon_pairing_fail_reason',
        ),
        CheckConstraint('approved_epoch IS NULL OR approved_epoch >= 0', name='ck_daemon_pairing_approved_epoch'),
        CheckConstraint('epoch IS NULL OR epoch >= 1', name='ck_daemon_pairing_epoch'),
        CheckConstraint('resume_epoch IS NULL OR resume_epoch >= 1', name='ck_daemon_pairing_resume_epoch'),
        CheckConstraint(
            '(resume_owner_id IS NULL AND resume_epoch IS NULL)'
            " OR (intent = 'resume' AND resume_owner_id IS NOT NULL AND resume_epoch IS NOT NULL)",
            name='ck_daemon_pairing_resume_reference',
        ),
        CheckConstraint('poll_interval >= 5', name='ck_daemon_pairing_poll_interval'),
        CheckConstraint('code_hash IS NULL OR octet_length(code_hash) = 32', name='ck_daemon_pairing_code_hash_length'),
        CheckConstraint(
            'device_code_hash IS NULL OR octet_length(device_code_hash) = 32',
            name='ck_daemon_pairing_device_code_hash_length',
        ),
        CheckConstraint(
            'user_code_hash IS NULL OR octet_length(user_code_hash) = 32',
            name='ck_daemon_pairing_user_code_hash_length',
        ),
        Index(
            'uq_daemon_pairing_code_hash',
            'code_hash',
            unique=True,
            postgresql_where=text('code_hash IS NOT NULL'),
        ),
        Index(
            'uq_daemon_pairing_device_code_hash',
            'device_code_hash',
            unique=True,
            postgresql_where=text('device_code_hash IS NOT NULL'),
        ),
        Index(
            'uq_daemon_pairing_user_code_hash',
            'user_code_hash',
            unique=True,
            postgresql_where=text('user_code_hash IS NOT NULL'),
        ),
        Index('ix_daemon_pairing_expires_at', 'expires_at'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    intent: Mapped[str] = mapped_column(Text)
    login_method: Mapped[str] = mapped_column(Text)
    device_id: Mapped[str] = mapped_column(Text)
    device_name: Mapped[str] = mapped_column(Text)
    os: Mapped[str] = mapped_column(Text)
    arch: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    owner_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
    state: Mapped[str] = mapped_column(Text)
    approved_epoch: Mapped[int | None] = mapped_column(Integer)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exchanged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fail_reason: Mapped[str | None] = mapped_column(Text)
    epoch: Mapped[int | None] = mapped_column(Integer)
    resume_owner_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
    resume_epoch: Mapped[int | None] = mapped_column(Integer)
    # Whether prepare carried the credential of the registration to resume. Neither it nor its digest is kept here.
    device_proven: Mapped[bool] = mapped_column(Boolean, server_default=text('false'))
    redirect_uri: Mapped[str | None] = mapped_column(Text)
    state_value: Mapped[str | None] = mapped_column(Text)
    code_challenge: Mapped[str | None] = mapped_column(Text)
    code_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    device_code_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    user_code_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    poll_interval: Mapped[int] = mapped_column(Integer, server_default='5')


class DaemonRegistration(Base):
    __tablename__ = 'daemon_registration'
    __table_args__ = (
        CheckConstraint('epoch >= 1', name='ck_daemon_registration_epoch'),
        CheckConstraint(
            "update_reason IS NULL OR update_reason IN ('protocol', 'capability')",
            name='ck_daemon_registration_update_reason',
        ),
        CheckConstraint('octet_length(credential_hash) = 32', name='ck_daemon_registration_credential_hash_length'),
        CheckConstraint(
            '(retired_at IS NULL AND retire_reason IS NULL) OR (retired_at IS NOT NULL AND retire_reason IS NOT NULL)',
            name='ck_daemon_registration_retire',
        ),
        Index(
            'uq_daemon_registration_active_owner',
            'owner_id',
            unique=True,
            postgresql_where=text('retired_at IS NULL'),
        ),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[str] = mapped_column(Text)
    device_name: Mapped[str] = mapped_column(Text)
    os: Mapped[str] = mapped_column(Text)
    arch: Mapped[str] = mapped_column(Text)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    credential_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    credential_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_hello_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    update_reason: Mapped[str | None] = mapped_column(Text)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retire_reason: Mapped[str | None] = mapped_column(Text)


class DaemonSession(Base):
    __tablename__ = 'daemon_session'
    __table_args__ = (
        ForeignKeyConstraint(
            ['owner_id', 'epoch'],
            ['daemon_registration.owner_id', 'daemon_registration.epoch'],
            ondelete='CASCADE',
        ),
    )

    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, unique=True)
    daemon_version: Mapped[str] = mapped_column(Text)
    capabilities: Mapped[list[str]] = mapped_column(JSONB)
    compatible: Mapped[bool] = mapped_column(Boolean)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the PC first compared what it holds in this session; until then it is given no new work.
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DaemonObservation(Base):
    __tablename__ = 'daemon_observation'
    __table_args__ = (
        ForeignKeyConstraint(
            ['owner_id', 'epoch'],
            ['daemon_registration.owner_id', 'daemon_registration.epoch'],
            ondelete='CASCADE',
        ),
        CheckConstraint('heartbeat_seq >= 0', name='ck_daemon_observation_seq'),
    )

    owner_id: Mapped[UUID] = mapped_column(primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Zero until the current session's first heartbeat is adopted.
    heartbeat_seq: Mapped[int] = mapped_column(BigInteger)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    isolation: Mapped[dict[str, object]] = mapped_column(JSONB)
    isolation_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    providers: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    capacity: Mapped[dict[str, object]] = mapped_column(JSONB)


class ProviderPolicy(Base):
    __tablename__ = 'provider_policy'
    __table_args__ = (
        CheckConstraint("provider IN ('claude', 'codex')", name='ck_provider_policy_provider'),
        CheckConstraint('revision >= 0', name='ck_provider_policy_revision'),
        CheckConstraint('revision > 0 OR enabled', name='ck_provider_policy_unsaved_enabled'),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey('account.id', ondelete='CASCADE'), primary_key=True)
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean)
