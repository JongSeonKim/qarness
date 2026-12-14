"""모든 테이블이 함께 쓰는 SQLAlchemy 기반 클래스와 열 타입."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, MetaData, TypeDecorator
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase

if TYPE_CHECKING:
    from sqlalchemy.engine import Dialect


def utc_now() -> datetime:
    return datetime.now(UTC)


class TimeZone(TypeDecorator[datetime]):
    """`timestamptz`에 UTC 시각으로 저장하고 읽는다. 시간대가 없는 값은 받지 않는다."""

    impl = DateTime(timezone=True)
    cache_ok = True

    @property
    def python_type(self) -> type[datetime]:
        return datetime

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError('Timestamp must include a timezone')
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class MappedBase(AsyncAttrs, DeclarativeBase):
    """모든 테이블의 등록부. 제약 이름을 고정해 마이그레이션이 만든 이름과 같게 한다.

    CHECK 제약과 트리거는 마이그레이션에만 둔다. 모델은 열, 키, 유일 제약, 색인만 적는다.
    """

    metadata = MetaData(
        naming_convention={
            'pk': 'pk_%(table_name)s',
            'fk': 'fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s',
            'uq': 'uq_%(table_name)s_%(column_0_N_name)s',
            'ix': 'ix_%(table_name)s_%(column_0_N_name)s',
        },
    )
