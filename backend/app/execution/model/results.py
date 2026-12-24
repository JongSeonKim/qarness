import builtins  # ruff:ignore[typing-only-standard-library-import]

from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    LargeBinary,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base


class ModelObservation(Base):
    """What one launch is known to have run with; the model is only what the CLI itself reported."""

    __tablename__ = 'model_observation'
    __table_args__ = (
        CheckConstraint(
            "(source = 'provider_event' AND observed_model IS NOT NULL) OR "
            "(source = 'unknown' AND observed_model IS NULL)",
            name='ck_model_observation_source',
        ),
    )
    launch_id: Mapped[UUID] = mapped_column(ForeignKey('launch.id'), primary_key=True)
    cli_version: Mapped[str | None] = mapped_column(Text)
    # The revision of the requested profile the PC says it applied.
    applied_revision: Mapped[int | None]
    observed_model: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)


class Artifact(Base):
    """A file the accepted end report of an assignment lists for one step."""

    __tablename__ = 'artifact'
    __table_args__ = (
        ForeignKeyConstraint(['job_id', 'assignment_no'], ['assignment.job_id', 'assignment.no']),
        CheckConstraint(
            "state IN ('declared','uploading','registered','quarantined','missing')", name='ck_artifact_state'
        ),
        CheckConstraint(
            '(upload_id IS NULL) = (upload_round IS NULL) AND (upload_round IS NULL OR upload_round > 0)',
            name='ck_artifact_upload',
        ),
        CheckConstraint(
            "(state IN ('quarantined','missing') AND size IS NULL AND reason IS NOT NULL AND "
            "reason ~ '^[a-z][a-z0-9_]{0,63}$') OR "
            "(state = 'registered' AND size IS NOT NULL AND size > 0 AND reason IS NULL) OR "
            "(state IN ('declared','uploading') AND reason IS NULL AND (size IS NULL OR size >= 0))",
            name='ck_artifact_settled',
        ),
    )
    job_id: Mapped[UUID] = mapped_column(primary_key=True)
    assignment_no: Mapped[int] = mapped_column(primary_key=True)
    artifact_id: Mapped[str] = mapped_column(Text, primary_key=True)
    step_id: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    upload_id: Mapped[str | None] = mapped_column(Text)
    upload_round: Mapped[int | None]
    size: Mapped[int | None] = mapped_column(BigInteger)
    reason: Mapped[str | None] = mapped_column(Text)


class Evidence(Base):
    """The stored original of one registered file."""

    __tablename__ = 'evidence'
    __table_args__ = (
        ForeignKeyConstraint(['run_id', 'step_id'], ['run_step.run_id', 'run_step.step_id']),
        UniqueConstraint('run_id', 'artifact_id'),
        CheckConstraint('octet_length(sha256) = 32', name='ck_evidence_hash'),
        CheckConstraint('bytes > 0', name='ck_evidence_bytes'),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    step_id: Mapped[str] = mapped_column(Text)
    artifact_id: Mapped[str] = mapped_column(Text)
    object_key: Mapped[str] = mapped_column(Text, unique=True)
    bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[builtins.bytes] = mapped_column(LargeBinary)
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Seal(Base):
    """The files of one launch as they stood when its run ended. It never changes."""

    __tablename__ = 'seal'
    __table_args__ = (CheckConstraint('octet_length(manifest_hash) = 32', name='ck_seal_hash'),)
    launch_id: Mapped[UUID] = mapped_column(ForeignKey('launch.id'), primary_key=True)
    manifest_hash: Mapped[bytes] = mapped_column(LargeBinary)
    items: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    sealed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
