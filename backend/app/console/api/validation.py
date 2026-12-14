"""새 콘솔 응답은 캐시를 끄고 유효성 오류에서 입력 원문을 숨긴다."""

from typing import TYPE_CHECKING, Any

from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException

from backend.app.console.schema.setup import SetupError
from backend.common.errors import NO_STORE, error_response

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from fastapi import Request, Response


class ConsoleRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def validated(request: Request) -> Response:
            try:
                response = await handler(request)
            except RequestValidationError:
                return error_response(422, 'INVALID_PAYLOAD', '입력 형식을 확인하세요.')
            except HTTPException as exc:
                if exc.status_code != 400:
                    raise
                return error_response(422, 'INVALID_PAYLOAD', '입력 형식을 확인하세요.')
            response.headers.update(NO_STORE)
            return response

        return validated


def errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {'model': SetupError} for status in statuses}
