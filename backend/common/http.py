from typing import TYPE_CHECKING, Annotated
from uuid import UUID, uuid4

from fastapi import Depends, Request

from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from fastapi import Response

COOKIE_NAME = '__Host-qarness-web-session'


def request_id() -> UUID:
    value = get_request_trace_id()
    return UUID(value) if value else uuid4()


def client_ip(request: Request) -> str:
    # Uvicorn applies proxy headers only for its configured trusted peers.
    return request.client.host if request.client else 'unknown'


def install_cookie(response: Response, *, token: str, max_age: int) -> None:
    response.set_cookie(COOKIE_NAME, token, secure=True, httponly=True, samesite='strict', max_age=max_age)


RequestId = Annotated[UUID, Depends(request_id)]
ClientIP = Annotated[str, Depends(client_ip)]
