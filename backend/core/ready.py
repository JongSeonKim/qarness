"""`GET /ready`: 이 스택이 요청을 받을 준비가 되었는지와 초기 설정이 끝났는지 알린다."""

import asyncio
import logging

from enum import StrEnum
from typing import TYPE_CHECKING

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import SQLAlchemyError

from backend.app.system.domain.installation import InstallationState
from backend.app.system.service import installation_service
from backend.app.user.service import rbac_service
from backend.common.errors import NO_STORE
from backend.database.migrations import current_revisions, head_revision

if TYPE_CHECKING:
    from backend.core.conf import Settings
    from backend.core.storage import ObjectStore
    from backend.database.db import Database

log = logging.getLogger(__name__)
router = APIRouter(tags=['상태'])


class ReadyState(StrEnum):
    setup_required = 'setup_required'
    ready = 'ready'
    unavailable = 'unavailable'


class Ready(BaseModel):
    model_config = ConfigDict(extra='forbid')

    state: ReadyState


class NotReadyError(Exception):
    """준비 검사 하나가 실패했다. 메시지는 검사 이름이며 응답에는 넣지 않는다."""


async def _check(settings: Settings, db: Database, store: ObjectStore) -> ReadyState:
    async with db.sessions() as session:
        if await current_revisions(session) != [head_revision()]:
            raise NotReadyError('schema')
        if not await rbac_service.seed_present(session):
            raise NotReadyError('seed')
        installation = await installation_service.read(session)
    if installation is None:
        raise NotReadyError('installation')
    if installation.instance_id != settings.INSTANCE_ID:
        raise NotReadyError('instance_id')
    if not await store.bucket_reachable():
        raise NotReadyError('bucket')
    return ReadyState.setup_required if installation.state == InstallationState.pending else ReadyState.ready


async def check_readiness(settings: Settings, db: Database, store: ObjectStore) -> ReadyState:
    """DB 연결, Alembic head, 시드, 설치 행과 instance_id, 버킷 HEAD를 본다. 하나라도 실패하면 unavailable이다.

    필수 설정은 프로세스가 시작할 때 `Settings`가 검사하므로, 설정이 틀린 서버는 여기까지 오지 않는다.
    """
    try:
        async with asyncio.timeout(settings.READY_TIMEOUT_SECONDS):
            return await _check(settings, db, store)
    except NotReadyError as exc:
        log.warning('준비 검사 실패: %s', exc)
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        log.warning('준비 검사 실패: %s', type(exc).__name__)
    return ReadyState.unavailable


@router.get(
    '/ready',
    summary='준비 상태',
    response_model=Ready,
    responses={503: {'model': Ready, 'description': '준비되지 않음(state=unavailable)'}},
)
async def get_ready(request: Request) -> JSONResponse:
    """인증 없이 부른다. 준비되면 200과 `setup_required` 또는 `ready`, 아니면 503과 `unavailable`이다."""
    state = request.app.state
    result = await check_readiness(state.settings, state.db, state.store)
    status = 503 if result is ReadyState.unavailable else 200
    return JSONResponse({'state': result.value}, status_code=status, headers=NO_STORE)
