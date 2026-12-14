from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(tags=['상태'])


class Health(BaseModel):
    model_config = ConfigDict(extra='forbid')

    status: Literal['ok']
    build_commit: str = Field(serialization_alias='buildCommit')


@router.get('/health', summary='API 프로세스 생존 확인')
async def get_health(request: Request) -> Health:
    """프로세스가 요청을 받을 수 있는지만 알린다. DB와 버킷 상태는 `/ready`가 본다."""
    return Health(status='ok', build_commit=request.app.state.settings.BUILD_COMMIT)
