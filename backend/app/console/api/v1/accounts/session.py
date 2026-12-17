from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from backend.app.console.api.v1.accounts.contract import AccountRoute, account_errors
from backend.app.console.api.v1.accounts.security import (
    COOKIE_NAME,
    client_ip,
    install_cookie,
    principal_for,
    request_id,
    require_account_header,
    require_origin,
)
from backend.app.console.schema import ChangeOwnPassword, ChangeTemporaryPassword, CurrentUser, Login, LoginResult
from backend.app.console.service import accounts as service
from backend.app.user.service.passwords import FailureLimit, hash_password
from backend.app.user.service.sessions import now_utc, revoke_session
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import CurrentReadSession, CurrentSessionFactory, open_request_session, request_transaction

router = APIRouter(route_class=AccountRoute)


@router.post('/login', dependencies=[Depends(require_origin)], responses=account_errors(401, 403, 409, 422, 429, 503))
async def login_console(
    request: Request, response: Response, body: Login, sessions: CurrentSessionFactory
) -> LoginResult:
    async with request_transaction(sessions) as db:
        result = await service.login(db, body, ip=client_ip(request), request_id=request_id())
    if isinstance(result, ContractFailureError):
        raise result
    install_cookie(response, result.session)
    return result.result


@router.get('/me', responses=account_errors(401, 403, 409, 503))
async def read_console_identity(request: Request, db: CurrentReadSession) -> CurrentUser:
    principal = await principal_for(request, db)
    return await service.current_user(db, principal)


@router.delete(
    '/session', status_code=204, dependencies=[Depends(require_origin)], responses=account_errors(403, 409, 503)
)
async def logout_console(request: Request, response: Response, sessions: CurrentSessionFactory) -> None:
    async with request_transaction(sessions) as db:
        try:
            principal = await principal_for(request, db, restricted_ok=True, lock=True)
        except ContractFailureError as exc:
            if exc.status != 401:
                raise
        else:
            if not principal.restricted:
                require_account_header(request, principal.account.id)
            await revoke_session(db, principal.session.id, now=now_utc())
    response.delete_cookie(COOKIE_NAME, secure=True, httponly=True, samesite='strict')


@router.put(
    '/me/password',
    status_code=204,
    dependencies=[Depends(require_origin)],
    responses=account_errors(401, 403, 409, 422, 429, 503),
)
async def change_console_password(
    request: Request,
    response: Response,
    body: ChangeOwnPassword | ChangeTemporaryPassword,
    sessions: CurrentSessionFactory,
) -> None:
    async with open_request_session(sessions) as db:
        principal = await principal_for(request, db, restricted_ok=True)
        require_account_header(request, principal.account.id)
        _require_password_input(body, restricted=principal.restricted)
        email = principal.account.email_norm
        user_id: UUID = principal.account.id

    hashed = await hash_password(body.new_password)
    limiter = FailureLimit(email, client_ip(request)) if isinstance(body, ChangeOwnPassword) and email else None
    async with request_transaction(sessions) as db:
        if limiter is not None:
            await limiter.lock(db)
        principal = await principal_for(request, db, restricted_ok=True, lock=True)
        require_account_header(request, principal.account.id)
        if principal.account.id != user_id:
            raise ContractFailureError('SESSION_EXPIRED')
        _require_password_input(body, restricted=principal.restricted)
        result = await service.change_password(
            db,
            principal,
            current_password=body.current_password if isinstance(body, ChangeOwnPassword) else None,
            new_password=body.new_password,
            hashed=hashed,
            limiter=limiter,
            request_id=request_id(),
        )
    if isinstance(result, ContractFailureError):
        raise result
    install_cookie(response, result)


def _require_password_input(body: ChangeOwnPassword | ChangeTemporaryPassword, *, restricted: bool) -> None:
    if restricted == isinstance(body, ChangeOwnPassword):
        raise ContractFailureError('INVALID_PAYLOAD')
