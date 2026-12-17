from typing import TYPE_CHECKING

from backend.app.console.schema import ChangeOwnPassword
from backend.app.console.service import accounts as service
from backend.app.user import security
from backend.app.user.service import passwords
from backend.app.user.service import sessions as user_sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import open_request_session, request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.console.schema import ChangeTemporaryPassword, Login
    from backend.database.db import SessionFactory


async def login_console(body: Login, sessions: SessionFactory, ip: str, event_id: UUID) -> service.LoginSuccess:
    async with request_transaction(sessions) as db:
        result = await service.login(db, body, ip=ip, request_id=event_id)
    if isinstance(result, ContractFailureError):
        raise result
    return result


async def logout_console(credentials: security.SessionCredentials, sessions: SessionFactory) -> None:
    async with request_transaction(sessions) as db:
        try:
            principal = await security.principal_for(credentials, db, restricted_ok=True, lock=True)
        except ContractFailureError as exc:
            if exc.status != 401:
                raise
        else:
            if not principal.restricted:
                security.require_tab_user(credentials, principal.account.id)
            await user_sessions.revoke_session(db, principal.session.id, now=user_sessions.now_utc())


async def change_password(
    credentials: security.SessionCredentials,
    body: ChangeOwnPassword | ChangeTemporaryPassword,
    sessions: SessionFactory,
    ip: str,
    event_id: UUID,
) -> user_sessions.IssuedSession:
    async with open_request_session(sessions) as db:
        principal = await security.principal_for(credentials, db, restricted_ok=True)
        security.require_tab_user(credentials, principal.account.id)
        _require_password_input(body, restricted=principal.restricted)
        email = principal.account.email_norm
        user_id: UUID = principal.account.id

    hashed = await passwords.hash_password(body.new_password)
    limiter = passwords.FailureLimit(email, ip) if isinstance(body, ChangeOwnPassword) and email else None
    async with request_transaction(sessions) as db:
        if limiter is not None:
            await limiter.lock(db)
        principal = await security.principal_for(credentials, db, restricted_ok=True, lock=True)
        security.require_tab_user(credentials, principal.account.id)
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
            request_id=event_id,
        )
    if isinstance(result, ContractFailureError):
        raise result
    return result


def _require_password_input(body: ChangeOwnPassword | ChangeTemporaryPassword, *, restricted: bool) -> None:
    if restricted == isinstance(body, ChangeOwnPassword):
        raise ContractFailureError('INVALID_PAYLOAD')
