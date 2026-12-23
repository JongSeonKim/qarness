from typing import TYPE_CHECKING

from backend.app.system.service import audit
from backend.app.system.service import instance as instance_service
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service.daemon import (
    AuthorizationRedirect,
    IssuedToken,
    PreparedPairing,
    Refusal,
    TokenRefused,
)
from backend.common.daemon_contract import format_contract_time
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.app.daemon.schema.messages import AuthorizationCodeTokenForm, AuthorizeForm, PrepareRequest
    from backend.database.db import SessionFactory


async def _instance_id(db: object) -> str:
    from backend.database import AsyncSession

    assert isinstance(db, AsyncSession)
    instance_id = await instance_service.read_instance_id(db)
    if instance_id is None:
        raise ContractFailureError('UNAVAILABLE')
    return instance_id


async def prepare(factory: SessionFactory, request: PrepareRequest, ip: str) -> PreparedPairing | Refusal:
    now = user_daemon.now_utc()
    async with request_transaction(factory) as db:
        instance_id = await _instance_id(db)
        outcome = await user_daemon.prepare(
            db,
            now=now,
            instance_id=instance_id,
            intent=request.intent,
            login_method=request.login_method,
            device_id=request.device_id,
            device_name=request.device_name,
            os=request.os,
            arch=request.arch,
            observed_at=request.observed_at,
            isolation_ready=request.isolation.ready,
            ip=ip,
        )
        if not isinstance(outcome, Refusal):
            await db.flush()
        return outcome


async def authorize(factory: SessionFactory, form: AuthorizeForm, ip: str) -> AuthorizationRedirect | Refusal:
    now = user_daemon.now_utc()
    async with request_transaction(factory) as db:
        return await user_daemon.authorize_browser(
            db,
            now=now,
            pairing_id=form.registration_request_id,
            redirect_uri=form.redirect_uri,
            state=form.state,
            code_challenge=form.code_challenge,
            ip=ip,
        )


async def exchange(
    factory: SessionFactory,
    *,
    form: AuthorizationCodeTokenForm,
    ip: str,
    request_id: UUID,
) -> IssuedToken | TokenRefused | Refusal:
    now = user_daemon.now_utc()
    async with request_transaction(factory) as db:
        instance_id = await _instance_id(db)
        outcome = await user_daemon.exchange_authorization_code(
            db,
            now=now,
            instance_id=instance_id,
            code=form.code,
            redirect_uri=form.redirect_uri,
            code_verifier=form.code_verifier,
            ip=ip,
        )
        if isinstance(outcome, IssuedToken):
            audit.record_daemon_connection(
                db,
                event=audit.AuditEvent.DAEMON_REPLACED if outcome.replaced else audit.AuditEvent.DAEMON_APPROVED,
                actor_id=outcome.owner_id,
                actor_role=outcome.actor_role,
                subject_id=outcome.pairing_id,
                request_id=request_id,
                at=now,
            )
        return outcome


async def reject_device(factory: SessionFactory, *, ip: str) -> Refusal:
    now = user_daemon.now_utc()
    async with request_transaction(factory) as db:
        refusal = await user_daemon.check_auth_rate_limit(db, now=now, ip=ip)
        if refusal is not None:
            return refusal
        return Refusal('invalid_request')


def prepare_response(outcome: PreparedPairing) -> dict[str, str]:
    return {
        'controller_id': outcome.controller_id,
        'registration_request_id': outcome.registration_request_id,
        'expires_at': format_contract_time(outcome.expires_at),
        'check_expires_at': format_contract_time(outcome.check_expires_at),
    }


def token_response(outcome: IssuedToken) -> dict[str, object]:
    return {
        'controller_id': outcome.controller_id,
        'account_ref': outcome.account_ref,
        'device_id': outcome.device_id,
        'device_epoch': outcome.device_epoch,
        'access_token': outcome.access_token,
        'token_type': 'Bearer',
        'expires_at': format_contract_time(outcome.expires_at),
    }
