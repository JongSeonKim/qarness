"""모든 기능의 모델을 한 등록부(MappedBase.metadata)에 모은다. Alembic과 스키마 비교 시험이 쓴다."""

from backend.app.catalog import model as catalog_model
from backend.app.guide import model as guide_model
from backend.app.system import model as system_model
from backend.app.user import model as user_model
from backend.common.model import MappedBase

metadata = MappedBase.metadata

__all__ = ['catalog_model', 'guide_model', 'metadata', 'system_model', 'user_model']
