from fastapi import APIRouter, Depends, Request, Response

from backend.app.daemon.api.errors import oauth_error, plain_error
from backend.app.daemon.domain.errors import InvalidMessageError
from backend.app.daemon.schema.messages import (
    DeviceResponse,
    TokenResponse,
    parse_authorize,
    parse_device,
    parse_token,
)
from backend.app.daemon.service import registration as registration_service
from backend.app.user.service.daemon import (
    DeviceAuthorization,
    Refusal,
    TokenRefused,
)
from backend.common.daemon_contract import DAEMON_BODY_MAX_BYTES
from backend.common.http import ClientIP, RequestId
from backend.common.response.contract_error import ContractError
from backend.core.conf import settings
from backend.database.db import CurrentSessionFactory
from backend.middleware.body_limit_middleware import RequestBodyLimit
from backend.utils.serializers import MsgSpecJSONResponse

router = APIRouter(prefix='/auth')


@router.post(
    '/authorize',
    dependencies=[Depends(RequestBodyLimit(DAEMON_BODY_MAX_BYTES))],
    responses={status: {'model': ContractError} for status in (400, 413, 429, 503)},
)
async def authorize_browser_login(
    request: Request,
    factory: CurrentSessionFactory,
    ip: ClientIP,
) -> Response:
    try:
        form = parse_authorize(await request.body(), request.headers.get('content-type', ''))
    except InvalidMessageError:
        return plain_error('invalid_request', status=400, retryable=False)
    outcome = await registration_service.authorize(factory, form, ip)
    if isinstance(outcome, Refusal):
        if outcome.code == 'rate_limited':
            return plain_error('rate_limited', status=429, retryable=True, retry_after=outcome.retry_after)
        return plain_error('invalid_request', status=400, retryable=False)
    return Response(status_code=303, headers={'Location': outcome.location})


@router.post(
    '/token',
    response_model=TokenResponse,
    dependencies=[Depends(RequestBodyLimit(DAEMON_BODY_MAX_BYTES))],
    responses={status: {'model': ContractError} for status in (400, 413, 429, 503)},
)
async def exchange_authorization_code(
    request: Request,
    factory: CurrentSessionFactory,
    ip: ClientIP,
    event_id: RequestId,
) -> Response:
    try:
        form = parse_token(await request.body(), request.headers.get('content-type', ''))
    except InvalidMessageError:
        return oauth_error('invalid_request')
    outcome = await registration_service.exchange(
        factory,
        form=form,
        ip=ip,
        request_id=event_id,
        review_dispatch_enabled=request.app.state.review_dispatch_enabled,
    )
    if isinstance(outcome, Refusal):
        if outcome.code == 'rate_limited':
            return plain_error('rate_limited', status=429, retryable=True, retry_after=outcome.retry_after)
        return oauth_error('invalid_request')
    if isinstance(outcome, TokenRefused):
        return oauth_error(outcome.error)
    return MsgSpecJSONResponse(registration_service.token_response(outcome), status_code=200)


@router.post(
    '/device',
    response_model=DeviceResponse,
    dependencies=[Depends(RequestBodyLimit(DAEMON_BODY_MAX_BYTES))],
    responses={status: {'model': ContractError} for status in (400, 413, 429, 503)},
)
async def start_device_code_login(
    request: Request,
    factory: CurrentSessionFactory,
    ip: ClientIP,
) -> Response:
    try:
        form = parse_device(await request.body(), request.headers.get('content-type', ''))
    except InvalidMessageError:
        outcome = await registration_service.reject_device(factory, ip=ip)
    else:
        origin = settings.PUBLIC_ORIGIN or f'http://{settings.WEB_HOST}:59010'
        outcome = await registration_service.start_device(
            factory,
            form=form,
            ip=ip,
            verification_uri=f'{origin}/daemon/connect',
        )
    if isinstance(outcome, Refusal):
        if outcome.code == 'rate_limited':
            return plain_error('rate_limited', status=429, retryable=True, retry_after=outcome.retry_after)
        if outcome.code == 'expired_token':
            return oauth_error('expired_token')
        return oauth_error('invalid_request')
    if isinstance(outcome, DeviceAuthorization):
        return MsgSpecJSONResponse(registration_service.device_response(outcome), status_code=200)
    return oauth_error('invalid_request')
