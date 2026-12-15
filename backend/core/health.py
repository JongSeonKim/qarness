from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field

from backend.core.conf import settings

router = APIRouter(tags=['헬스체크'])


class HealthData(BaseModel):
    """Public liveness response defined by the E05 contract."""

    status: Literal['ok'] = Field(description='API 프로세스가 요청을 처리할 수 있는 상태')
    build_commit: str = Field(serialization_alias='buildCommit', description='컨트롤러 빌드의 소스 커밋')


@router.get('/health', summary='API 프로세스 생존 여부 확인')
async def check_health() -> HealthData:
    return HealthData(status='ok', build_commit=settings.BUILD_COMMIT)


@router.head('/health', summary='API 프로세스 생존 여부 확인')
async def head_health() -> Response:
    return Response()


class ReadinessData(BaseModel):
    """Public readiness response defined by the E05 contract."""

    state: Literal['setup_required', 'ready', 'unavailable']


@router.get('/ready', summary='컨트롤러 준비 여부 확인', status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
async def check_readiness(response: Response) -> ReadinessData:
    # Installation state is unknown until the setup service is wired.
    response.headers['Cache-Control'] = 'no-store'
    return ReadinessData(state='unavailable')


@router.head('/ready', summary='컨트롤러 준비 여부 확인', status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
async def head_readiness() -> Response:
    return Response(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, headers={'Cache-Control': 'no-store'})
