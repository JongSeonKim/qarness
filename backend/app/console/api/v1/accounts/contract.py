from typing import TYPE_CHECKING

from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from backend.common.exception.contract_failure import ContractFailureError
from backend.common.response.contract_error import ContractError
from backend.database.errors import DatabaseOperationError
from backend.utils.serializers import MsgSpecJSONResponse

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine
    from typing import Any

    from fastapi import Request, Response

    from backend.common.response.openapi import OpenAPIResponses


class AccountRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        route = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                response = await route(request)
            except RequestValidationError:
                response = failure_response(ContractFailureError('INVALID_PAYLOAD'))
            except DatabaseOperationError:
                response = failure_response(ContractFailureError('UNAVAILABLE'))
            except ContractFailureError as failure:
                response = failure_response(failure)
            if response.status_code == 401:
                if any(name in request.cookies for name in ('qarness_access', 'qarness_refresh')):
                    await request.app.state.report_isolation('legacy_cookie')
                if request.url.path.startswith('/api/v1/author/') and request.headers.get('authorization'):
                    await request.app.state.report_isolation('author_credential')
            response.headers['Cache-Control'] = 'no-store'
            return response

        return handler


def failure_response(failure: ContractFailureError) -> Response:
    headers = {'Retry-After': str(failure.retry_after)} if failure.retry_after else {}
    error = ContractError(
        code=failure.code,
        reason=failure.code.replace('_', ' ').capitalize(),
        retryable=failure.status in (429, 503),
    )
    return MsgSpecJSONResponse(error.model_dump(), status_code=failure.status, headers=headers)


def account_errors(*statuses: int) -> OpenAPIResponses:
    return {status: {'model': ContractError, 'description': '계정 요청 오류'} for status in statuses}
