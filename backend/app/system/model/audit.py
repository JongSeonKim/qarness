from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from backend.common.model import MappedBase, TimeZone


class Audit(MappedBase):
    """추가 전용 감사 기록. 수정과 삭제는 마이그레이션 0001의 트리거가 막는다. 비밀 원문은 넣지 않는다."""

    __tablename__ = 'audit'
    __table_args__ = (
        Index('ix_audit_at', 'at'),
        Index('ix_audit_request_id', 'request_id'),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    actor_id: Mapped[UUID | None]
    event: Mapped[str] = mapped_column(Text)
    subject_id: Mapped[UUID | None]
    request_id: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(TimeZone, server_default=func.now())
    # 속성 이름 `metadata`는 SQLAlchemy가 쓰므로 열 이름만 metadata로 둔다.
    details: Mapped[dict[str, Any]] = mapped_column('metadata', JSONB, server_default=text("'{}'::jsonb"))
