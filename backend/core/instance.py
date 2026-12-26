from typing import Literal

from backend.core.conf import settings


def instance_mismatch(instance_id: str | None) -> Literal['missing_instance', 'instance_id_mismatch'] | None:
    if instance_id is None:
        return 'missing_instance'
    if instance_id != settings.INSTANCE_ID:
        return 'instance_id_mismatch'
    return None
