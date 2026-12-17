from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from backend.core.conf import settings
from backend.core.installation import EntryState
from backend.utils.serializers import MsgSpecJSONResponse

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

    state: EntryState


def readiness_status(state: EntryState) -> int:
    return status.HTTP_503_SERVICE_UNAVAILABLE if state == EntryState.UNAVAILABLE else status.HTTP_200_OK


@router.get('/ready', summary='컨트롤러 준비 여부 확인', responses={503: {'model': ReadinessData}})
async def check_readiness(request: Request, response: Response) -> ReadinessData:
    state = await request.app.state.read_entry_state()
    response.status_code = readiness_status(state)
    response.headers['Cache-Control'] = 'no-store'
    return ReadinessData(state=state)


@router.head('/ready', summary='컨트롤러 준비 여부 확인', responses={503: {'description': '서버 상태 확인 실패'}})
async def head_readiness(request: Request) -> Response:
    state = await request.app.state.read_entry_state()
    response = MsgSpecJSONResponse(
        {'state': state}, status_code=readiness_status(state), headers={'Cache-Control': 'no-store'}
    )
    response.body = b''
    return response
