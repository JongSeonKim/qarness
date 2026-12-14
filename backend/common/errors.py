"""공통 오류 본문 `Error {code, reason, retryable, target?}`."""

from typing import Any

from starlette.responses import JSONResponse

NO_STORE = {'Cache-Control': 'no-store'}


def error_body(
    code: str, reason: str, *, retryable: bool = False, target: dict[str, Any] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {'code': code, 'reason': reason, 'retryable': retryable}
    if target is not None:
        body['target'] = target
    return body


def error_response(status: int, code: str, reason: str, *, retryable: bool = False) -> JSONResponse:
    """오류 본문을 담은 응답. 오류 응답은 저장하지 않게 한다."""
    return JSONResponse(error_body(code, reason, retryable=retryable), status_code=status, headers=NO_STORE)


class RequestError(Exception):
    """HTTP 요청을 안정적인 공통 오류로 거절한다."""

    def __init__(self, status: int, code: str, reason: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.reason = reason
        self.retryable = retryable

    def response(self) -> JSONResponse:
        return error_response(self.status, self.code, self.reason, retryable=self.retryable)
