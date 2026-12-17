from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from backend.app.system import model as system_model
from backend.app.system.crud import audit as audit_crud
from backend.app.system.domain.install_guide import (
    GuideDeployment as GuideDeployment,  # ruff:ignore[typing-only-first-party-import] - Runtime journal decoder.
)
from backend.app.system.domain.install_guide import GuideSetting as GuideSetting
from backend.app.system.domain.install_guide import parse_install_guide as parse_install_guide

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def import_deployment(db: AsyncSession, deployment: GuideDeployment) -> None:
    await audit_crud.insert_install_guide_event(
        db,
        system_model.Audit(
            id=uuid5(deployment.request_id, 'install_guide_url_changed'),
            event='install_guide_url_changed',
            source='operator',
            subject_type='instance',
            subject_id=uuid5(NAMESPACE_URL, f'qarness-instance:{deployment.instance_id}'),
            request_id=deployment.request_id,
            at=deployment.at,
            outcome=deployment.outcome,
            reason_code='INVALID_INSTALL_GUIDE_URL' if deployment.outcome == 'rejected' else None,
        ),
    )
