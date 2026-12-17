from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from fastapi import Request  # ruff:ignore[typing-only-third-party-import]

from backend.app.user.service.sessions import find_principal, now_utc
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings
from backend.core.origin import normalized_origin
from backend.utils.trace_id import get_request_trace_id

if TYPE_CHECKING:
    from fastapi import Response
    from sqlalchemy.ext.asyncio import AsyncSession

    from backend.app.user.service.sessions import IssuedSession, Principal

COOKIE_NAME = '__Host-qarness-web-session'
USER_HEADER = 'X-QA-User'


def require_origin(request: Request) -> None:
    allowed = settings.PUBLIC_ORIGIN or f'http://{settings.WEB_HOST}:59010'
    values = request.headers.getlist('origin')
    if len(values) != 1 or normalized_origin(values[0]) != allowed:
        raise ContractFailureError('ORIGIN_MISMATCH')


def require_account_header(request: Request, account_id: UUID) -> None:
    if request.headers.getlist(USER_HEADER) != [str(account_id)]:
        raise ContractFailureError('FORBIDDEN')


def request_id() -> UUID:
    value = get_request_trace_id()
    return UUID(value) if value else uuid4()


def client_ip(request: Request) -> str:
    # Uvicorn applies proxy headers only for its configured trusted peers.
    return request.client.host if request.client else 'unknown'


def install_cookie(response: Response, session: IssuedSession) -> None:
    response.set_cookie(
        COOKIE_NAME, session.token, secure=True, httponly=True, samesite='strict', max_age=session.max_age
    )


async def principal_for(
    request: Request, db: AsyncSession, *, restricted_ok: bool = False, lock: bool = False
) -> Principal:
    token = request.cookies.get(COOKIE_NAME)
    if not token or len(token) > 4096:
        raise ContractFailureError('SESSION_EXPIRED')
    principal = await find_principal(db, token, lock=lock)
    if principal is None:
        raise ContractFailureError('SESSION_EXPIRED')
    now = now_utc()
    temporary_expiry = principal.account.temporary_password_expires_at
    if restricted_ok and temporary_expiry is not None and now >= temporary_expiry:
        raise ContractFailureError('TEMPORARY_PASSWORD_EXPIRED')
    if now >= principal.session.expires_at:
        raise ContractFailureError('SESSION_EXPIRED')
    if principal.restricted and not restricted_ok:
        raise ContractFailureError('PASSWORD_CHANGE_REQUIRED')
    return principal
