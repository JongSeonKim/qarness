"""설치 행 읽기와 초기화 단계의 상태 전이."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select, text

from backend.app.system.domain.installation import InstallationState
from backend.app.system.model import Installation
from backend.app.system.service import audit_service

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

SECRET_INSTALLED = 'setup.secret_installed'
SECRET_REPLACED = 'setup.secret_replaced'


@dataclass(frozen=True, slots=True)
class InstallationView:
    instance_id: UUID
    state: InstallationState


async def read(session: AsyncSession) -> InstallationView | None:
    """설치 행을 잠그지 않고 읽는다. 테이블이나 행이 없으면 None이다."""
    if not await session.scalar(text("SELECT to_regclass('installation') IS NOT NULL")):
        return None
    row = (await session.execute(select(Installation.instance_id, Installation.state))).one_or_none()
    if row is None:
        return None
    return InstallationView(instance_id=row.instance_id, state=InstallationState(row.state))


async def lock(session: AsyncSession) -> Installation | None:
    """설치 행을 `FOR UPDATE`로 잠그고 읽는다."""
    return await session.scalar(select(Installation).with_for_update())


async def install(session: AsyncSession, *, instance_id: UUID, digest: bytes) -> None:
    """빈 설치에 `pending` 행을 만들고 감사를 남긴다."""
    session.add(Installation(instance_id=instance_id, state=InstallationState.pending, setup_digest=digest))
    await session.flush()
    await audit_service.record(session, SECRET_INSTALLED, details={'instance_id': str(instance_id)})


async def replace_digest(session: AsyncSession, installation: Installation, *, digest: bytes) -> None:
    """잠근 `pending` 행의 설정 비밀 digest를 바꾸고 감사를 남긴다. 상태와 계정 수 확인은 호출한 쪽이 한다."""
    if installation.state != InstallationState.pending:
        raise ValueError('pending 상태에서만 설정 비밀을 바꿀 수 있습니다')
    installation.setup_digest = digest
    await session.flush()
    await audit_service.record(session, SECRET_REPLACED, details={'instance_id': str(installation.instance_id)})
