from typing import TYPE_CHECKING

from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from uvicorn.protocols.http.h11_impl import STATUS_PHRASES

from backend.common.daemon_contract import plain_error_body
from backend.common.exception.contract_failure import AuthorCredentialsError, ContractFailureError
from backend.common.exception.errors import BaseExceptionError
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
    """
    Get return status code (available status codes based on RFC definition)

    `python status code standard support <https://github.com/python/cpython/blob/6e3cc72afeaee2532b4327776501eb8234ac787b/Lib/http/__init__.py#L7>`__

    `IANA status code registration table <https://www.iana.org/assignments/http-status-codes/http-status-codes.xhtml>`__

    :param status_code: HTTP status code
    :return:
    """
    try:
        STATUS_PHRASES[status_code]
    except Exception:
        return StandardResponseCode.HTTP_400

    return status_code


def _validation_exception_handler() -> JSONResponse:
    """
    Data validation exception handling

    """
    return MsgSpecJSONResponse(
        status_code=StandardResponseCode.HTTP_422,
        content=error_envelope(
            code=StandardResponseCode.HTTP_422,
            msg='Invalid request parameters',
            trace_id=get_request_trace_id(),
        ),
    )


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """
    Global HTTP exception handling

    :param request: FastAPI request object
    :param exc: HTTP exception
    :return:
    """
    # Production masks only the message; the code stays the status the client receives.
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
    """
    FastAPI data validation exception handling

    :param request: FastAPI request object
    :param exc: Validation exception
    :return:
    """
    if uses_v1_contract(request.scope):
        return _plain_error('invalid_request', retryable=False, status_code=400)
    if uses_console_contract(request.scope, getattr(request.app.state, 'contract_prefixes', ())):
        return _contract_failure(ContractFailureError('INVALID_PAYLOAD'))
    return _validation_exception_handler()


async def pydantic_validation_exception_handler(
    request: Request,
    exc: ValidationError,
) -> JSONResponse:
    """
    Pydantic data validation exception handling

    :param request: Request object
    :param exc: Validation exception
    :return:
    """
    if uses_v1_contract(request.scope):
        return _plain_error('invalid_request', retryable=False, status_code=400)
    return _validation_exception_handler()


async def assertion_error_handler(request: Request, exc: AssertionError) -> JSONResponse:
    """
    Assertion error handling

    :param request: FastAPI request object
    :param exc: Assertion error
    :return:
    """
    return MsgSpecJSONResponse(
        status_code=StandardResponseCode.HTTP_500,
        content=error_envelope(
            code=StandardResponseCode.HTTP_500,
            msg=CustomResponseCode.HTTP_500.msg,
            trace_id=get_request_trace_id(),
        ),
    )


async def custom_exception_handler(request: Request, exc: BaseExceptionError) -> JSONResponse:
    """
    Global custom exception handling

    :param request: FastAPI request object
    :param exc: Custom exception
    :return:
    """
    status_code = exc.http_status if exc.http_status is not None else _get_exception_code(exc.code)
    return MsgSpecJSONResponse(
        status_code=status_code,
        content=error_envelope(code=exc.code, msg=str(exc.msg), data=exc.data or None, trace_id=get_request_trace_id()),
        background=exc.background,
        headers=exc.headers,
    )


async def server_error_handler(request: Request, exc: Exception) -> Response:
    """
    Answer an exception that no routed handler caught.

    Starlette keeps a single handler for `Exception` and status 500 and runs it in
    `ServerErrorMiddleware`, outside every user middleware. A business error raised outside
    routing keeps its own status and code. Other errors use the generic 500 envelope.

    :param request: FastAPI request object
    :param exc: Uncaught exception
    :return:
    """
    if isinstance(exc, BaseExceptionError):
        response = await custom_exception_handler(request, exc)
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
    if uses_v1_contract(request.scope):
        response.headers['Cache-Control'] = 'no-store'
    return response


def _add_cors_headers(request: Request, response: Response) -> None:
    """
    Add CORS headers to an error response answered outside the CORS middleware, so a browser can read its body.

    :param request: FastAPI request object
    :param response: Error response built by the handler
    :return:
    """
    origin = request.headers.get('origin')
    if not origin:
        return
    # Instantiate CORSMiddleware just to reuse its header-logic helpers.
    cors = CORSMiddleware(app=request.app, **cors_options(select_cors_policy()))
    response.headers.update(cors.simple_headers)

    # Credential-aware origin handling: when credentials (cookies) are
    # present, `Access-Control-Allow-Origin` cannot be `*`.
    has_cookie = 'cookie' in request.headers
    if cors.allow_all_origins and has_cookie:
        # Replace the wildcard with the actual request origin.
        response.headers['Access-Control-Allow-Origin'] = origin
    elif not cors.allow_all_origins and cors.is_allowed_origin(origin=origin):
        # Echo the allowed origin and add Vary so caches respect it.
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers.add_vary_header('Origin')


def register_exception(app: FastAPI) -> None:
    """Register global exception handlers on the FastAPI app."""
    # Starlette types every handler against Exception and dispatches by the registered class.
    app.add_exception_handler(ContractFailureError, contract_failure_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(DatabaseOperationError, database_failure_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(HTTPException, http_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(RequestValidationError, fastapi_validation_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(ValidationError, pydantic_validation_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(AssertionError, assertion_error_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(BaseExceptionError, custom_exception_handler)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(Exception, server_error_handler)
