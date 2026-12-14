from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, LargeBinary, Text, true
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from backend.common.model import MappedBase, TimeZone


class Installation(MappedBase):
    """설치 상태 단일 행.

    `pending`이면 설정 비밀의 digest가 있고, `closed`이면 digest가 없고 첫 관리자가 있다. `closed`는
    되돌릴 수 없다. 이 규칙은 마이그레이션 0001의 CHECK 제약과 트리거가 DB에서 강제한다.
    """

    __tablename__ = 'installation'

    singleton: Mapped[bool] = mapped_column(primary_key=True, default=True, server_default=true())
    instance_id: Mapped[UUID]
    state: Mapped[str] = mapped_column(Text)
    setup_digest: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(TimeZone, server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(TimeZone)
    admin_id: Mapped[UUID | None] = mapped_column(ForeignKey('account.id'))
