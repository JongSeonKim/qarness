from fastapi import APIRouter, Depends, Request

from backend.app.daemon.api.credentials import bearer_token
from backend.app.daemon.api.errors import plain_error, rate_limited
from backend.app.daemon.domain.errors import InvalidMessageError
from backend.app.daemon.schema.messages import PrepareResponse, parse_prepare
from backend.app.daemon.service import registration as registration_service
from backend.app.user.service.daemon import Refusal
from backend.common.daemon_contract import DAEMON_BODY_MAX_BYTES
from backend.common.http import ClientIP
from backend.common.response.contract_error import ContractError
from backend.database.db import CurrentSessionFactory
from backend.middleware.body_limit_middleware import RequestBodyLimit
from backend.utils.serializers import MsgSpecJSONResponse

router = APIRouter(prefix='/registrations')


@router.post(
    '/prepare',
    status_code=201,
    response_model=PrepareResponse,
    dependencies=[Depends(RequestBodyLimit(DAEMON_BODY_MAX_BYTES))],
    responses={status: {'model': ContractError} for status in (400, 413, 422, 429, 503)},
)
async def prepare_registration(
    request: Request,
    factory: CurrentSessionFactory,
    ip: ClientIP,
) -> MsgSpecJSONResponse:
    try:
        body = parse_prepare(await request.body())
    except InvalidMessageError:
        return plain_error('invalid_request', status=400, retryable=False)
    # A missing or unusable credential changes nothing about the answer; it only decides whether the web asks.
    credential = bearer_token(request.headers.get('authorization'))
    outcome = await registration_service.prepare(factory, body, ip, credential=credential)
    if isinstance(outcome, Refusal):
        if outcome.code == 'rate_limited':
            return rate_limited(outcome.retry_after)
        if outcome.code in ('preflight_stale', 'preflight_not_ready'):
            return plain_error(outcome.code, status=422, retryable=False)
        return plain_error('invalid_request', status=400, retryable=False)
    return MsgSpecJSONResponse(registration_service.prepare_response(outcome), status_code=201)
