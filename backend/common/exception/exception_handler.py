from typing import TYPE_CHECKING

from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from uvicorn.protocols.http.h11_impl import STATUS_PHRASES

from backend.common.daemon_contract import plain_error_body
from backend.common.exception.contract_failure import AuthorCredentialsError, ContractFailureError
from backend.common.response.contract_error import ContractError
from backend.common.response.response_code import (
    CustomResponseCode,
    StandardResponseCode,
)
from backend.common.response.response_schema import error_envelope
from backend.core.conf import settings
from backend.database.errors import DatabaseOperationError
from backend.middleware.contract_cache_middleware import uses_console_contract, uses_v1_contract
from backend.middleware.cors_middleware import cors_options, select_cors_policy
from backend.utils.serializers import MsgSpecJSONResponse
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    from starlette.responses import Response


def _contract_failure(exc: ContractFailureError) -> JSONResponse:
    headers = {'Retry-After': str(exc.retry_after)} if exc.retry_after else {}
    if isinstance(exc, AuthorCredentialsError):
        headers['WWW-Authenticate'] = 'Bearer realm="author"'
    error = ContractError(
        code=exc.code,
        reason='Unable to complete the request.' if exc.code == 'INTERNAL' else exc.code.replace('_', ' ').capitalize(),
        retryable=exc.status in (429, 503),
    )
    return MsgSpecJSONResponse(error.model_dump(), status_code=exc.status, headers=headers)


def _plain_error(
    code: str, *, retryable: bool, status_code: int, headers: dict[str, str] | None = None
) -> JSONResponse:
    return MsgSpecJSONResponse(
        plain_error_body(code, retryable=retryable),
        status_code=status_code,
        headers={'Cache-Control': 'no-store', **(headers or {})},
    )


async def contract_failure_handler(request: Request, exc: ContractFailureError) -> JSONResponse:
    if uses_v1_contract(request.scope):
        headers = {'Retry-After': str(exc.retry_after)} if exc.retry_after else None
        return _plain_error(
            exc.code.lower(), retryable=exc.status in (429, 503), status_code=exc.status, headers=headers
        )
    return _contract_failure(exc)


async def database_failure_handler(request: Request, exc: DatabaseOperationError) -> Response:
    if uses_v1_contract(request.scope):
        return _plain_error('unavailable', retryable=True, status_code=503)
    if uses_console_contract(request.scope, getattr(request.app.state, 'contract_prefixes', ())):
        return _contract_failure(ContractFailureError('UNAVAILABLE'))
    return await server_error_handler(request, exc)


def _get_exception_code(status_code: int) -> int:
    try:
        STATUS_PHRASES[status_code]
    except Exception:
        return StandardResponseCode.HTTP_400

    return status_code


def _validation_exception_handler() -> JSONResponse:
    return MsgSpecJSONResponse(
        status_code=StandardResponseCode.HTTP_422,
        content=error_envelope(
            code=StandardResponseCode.HTTP_422,
            msg='Invalid request parameters',
            trace_id=get_request_trace_id(),
        ),
    )


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    # HTTPException.detail can contain request data, so use a fixed message.
    if uses_v1_contract(request.scope) and exc.status_code in (404, 405):
        return _plain_error(
            'invalid_request',
            retryable=False,
            status_code=exc.status_code,
            headers=dict(exc.headers) if exc.headers else None,
        )
    status_code = _get_exception_code(exc.status_code)
    msg = CustomResponseCode.HTTP_400.msg
    return MsgSpecJSONResponse(
        status_code=status_code,
        content=error_envelope(code=status_code, msg=msg, trace_id=get_request_trace_id()),
        headers=exc.headers,
    )


async def fastapi_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    if uses_v1_contract(request.scope):
        return _plain_error('invalid_request', retryable=False, status_code=400)
    if uses_console_contract(request.scope, getattr(request.app.state, 'contract_prefixes', ())):
        return _contract_failure(ContractFailureError('INVALID_PAYLOAD'))
    return _validation_exception_handler()


async def pydantic_validation_exception_handler(
    request: Request,
    exc: ValidationError,
) -> JSONResponse:
    if uses_v1_contract(request.scope):
        return _plain_error('invalid_request', retryable=False, status_code=400)
    return _validation_exception_handler()


async def assertion_error_handler(request: Request, exc: AssertionError) -> JSONResponse:
    if uses_v1_contract(request.scope):
        return _plain_error('internal', retryable=True, status_code=500)
    return MsgSpecJSONResponse(
        status_code=StandardResponseCode.HTTP_500,
        content=error_envelope(
            code=StandardResponseCode.HTTP_500,
            msg=CustomResponseCode.HTTP_500.msg,
            trace_id=get_request_trace_id(),
        ),
    )


async def server_error_handler(request: Request, exc: Exception) -> Response:
    # Starlette runs the 500 handler outside user middleware, so the response needs its own CORS and cache headers.
    if uses_v1_contract(request.scope):
        response = _plain_error('internal', retryable=True, status_code=500)
    else:
        response = MsgSpecJSONResponse(
            status_code=StandardResponseCode.HTTP_500,
            content=error_envelope(
                code=StandardResponseCode.HTTP_500,
                msg=CustomResponseCode.HTTP_500.msg,
                trace_id=get_request_trace_id(),
            ),
        )
    if settings.MIDDLEWARE_CORS:
        _add_cors_headers(request, response)
    return response


def _add_cors_headers(request: Request, response: Response) -> None:
    origin = request.headers.get('origin')
    if not origin:
        return
    cors = CORSMiddleware(app=request.app, **cors_options(select_cors_policy()))
    response.headers.update(cors.simple_headers)

    # Browsers reject a wildcard origin on credentialed responses.
    has_cookie = 'cookie' in request.headers
    if cors.allow_all_origins and has_cookie:
        response.headers['Access-Control-Allow-Origin'] = origin
    elif not cors.allow_all_origins and cors.is_allowed_origin(origin=origin):
        # Caches must distinguish responses for different origins.
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers.add_vary_header('Origin')


def register_exception(app: FastAPI) -> None:
    # Starlette types every handler against Exception and dispatches by the registered class.
    app.add_exception_handler(ContractFailureError, contract_failure_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(DatabaseOperationError, database_failure_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(HTTPException, http_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(RequestValidationError, fastapi_validation_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(ValidationError, pydantic_validation_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(AssertionError, assertion_error_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(Exception, server_error_handler)
