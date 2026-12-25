from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

if TYPE_CHECKING:
    from starlette.background import BackgroundTask


class BaseExceptionError(Exception):
    """Base exception mixin class"""

    code: int

    def __init__(
        self,
        *,
        msg: str | None = None,
        data: Any = None,
        background: BackgroundTask | None = None,
        headers: dict[str, Any] | None = None,
        http_status: int | None = None,
    ) -> None:
        self.msg = msg
        self.data = data
        # The original background task: https://www.starlette.io/background/
        self.background = background
        self.headers = headers
        self.http_status = http_status


class HTTPError(HTTPException):
    """HTTP exception"""

    def __init__(self, *, code: int, msg: Any = None, headers: dict[str, Any] | None = None) -> None:
        super().__init__(status_code=code, detail=msg, headers=headers)
