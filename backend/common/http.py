from ipaddress import IPv6Address, IPv6Network, ip_address
from typing import TYPE_CHECKING, Annotated
from uuid import UUID, uuid4

from fastapi import Depends, Header, Request

from backend.common.exception.contract_failure import ContractFailureError
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from fastapi import Response

COOKIE_NAME = '__Host-qarness-web-session'


def request_id() -> UUID:
    value = get_request_trace_id()
    return UUID(value) if value else uuid4()


def _visitor_address(value: str) -> str | None:
    """Return one spelling per visitor, or None when the value is not an IP address."""
    try:
        # httptools leaves trailing whitespace on a header value.
        address = ip_address(value.strip(' \t'))
    except ValueError:
        return None
    if not isinstance(address, IPv6Address):
        return str(address)
    mapped = address.ipv4_mapped
    if mapped is not None:
        return str(mapped)
    # One subscriber usually holds a whole /64 and can change addresses inside it at will.
    return str(IPv6Network((int(address), 64), strict=False))


def client_ip(request: Request) -> str:
    """Identify the visitor for per-IP limits. An IPv6 visitor is identified by its /64 network."""
    header: str = request.app.state.client_ip_header
    values = request.headers.getlist(header) if header else []
    # A zone names an interface of this host, so only the peer address may carry one.
    if len(values) == 1 and '%' not in values[0] and (visitor := _visitor_address(values[0])):
        return visitor
    peer = request.client.host if request.client else 'unknown'
    return _visitor_address(peer) or peer


def install_cookie(response: Response, *, token: str, max_age: int) -> None:
    response.set_cookie(COOKIE_NAME, token, secure=True, httponly=True, samesite='strict', max_age=max_age)


def _idempotency_key(idempotency_key: Annotated[str, Header()]) -> str:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return idempotency_key


RequestId = Annotated[UUID, Depends(request_id)]
ClientIP = Annotated[str, Depends(client_ip)]
# Raises on a blank key, so a route declares it after the dependency that authenticates.
IdempotencyKey = Annotated[str, Depends(_idempotency_key)]
