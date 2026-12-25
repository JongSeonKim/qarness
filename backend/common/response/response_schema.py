from typing import Any, Literal

from pydantic import BaseModel, Field


class RequestValidationErrorResponse(BaseModel):
    """HTTP 422 response for input validation failures."""

    code: int = Field(description='입력 검증 또는 업무 규칙 오류 코드')
    msg: str = Field(description='오류 메시지')
    success: Literal[False] = Field(description='요청 성공 여부')
    data: dict[str, Any] | None = Field(description='Optional error data')
    trace_id: str = Field(description='요청 추적 식별자')


def error_envelope(*, code: int, msg: str, data: Any = None, trace_id: str | None = None) -> dict[str, Any]:
    """Build the failure body of every error status.

    Every handler, middleware, and probe that answers a failure uses this one shape. It stays a
    plain dict because the body-limit middleware encodes it before any request context exists.

    :param code: Business error code, or the HTTP status when the failure has none
    :param msg: Message the client shows
    :param data: Optional business error data
    :param trace_id: The request's trace id; omitted, never a placeholder, when the request has no context
    :return: The JSON-ready failure body
    """
    body: dict[str, Any] = {'code': code, 'msg': msg, 'success': False, 'data': data}
    if trace_id is not None:
        body['trace_id'] = trace_id
    return body
