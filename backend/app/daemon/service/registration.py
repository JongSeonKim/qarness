from typing import TYPE_CHECKING

from backend.app.console.service import environment, task_wake
from backend.app.daemon.schema.messages import AuthorizationCodeTokenForm
from backend.app.execution.service import device_work as execution_work
from backend.app.execution.service import dispatch
from backend.app.review.service import device_work as review_work
from backend.app.system.service import audit
from backend.app.system.service import instance as instance_service
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service import daemon_control
from backend.app.user.service.daemon import (
    AuthorizationRedirect,
    DeviceAuthorization,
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

    from backend.app.daemon.schema.messages import (
        AuthorizeForm,
        DeviceForm,
        PrepareRequest,
        TokenForm,
    )
    from backend.app.execution.service import launches
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def _instance_id(db: AsyncSession) -> str:
    instance_id = await instance_service.read_instance_id(db)
    if instance_id is None:
        raise ContractFailureError('UNAVAILABLE')
    return instance_id


async def prepare(
    factory: SessionFactory, request: PrepareRequest, ip: str, *, credential: str | None
) -> PreparedPairing | Refusal:
    now = daemon_control.now_utc()
    known = request.known_registration
    async with request_transaction(factory) as db:
        instance_id = await _instance_id(db)
        return await user_daemon.prepare(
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
            previous_request_id=request.previous_request_id,
            known_controller_id=known.controller_id if known is not None else None,
            known_account_ref=known.account_ref if known is not None else None,
            known_device_epoch=known.device_epoch if known is not None else None,
            credential=credential,
        )


async def authorize(factory: SessionFactory, form: AuthorizeForm, ip: str) -> AuthorizationRedirect | Refusal:
    async with request_transaction(factory) as db:
        return await user_daemon.authorize_browser(
            db,
            pairing_id=form.registration_request_id,
            redirect_uri=form.redirect_uri,
            state=form.state,
            code_challenge=form.code_challenge,
            ip=ip,
        )


async def exchange(
    factory: SessionFactory,
    *,
    form: TokenForm,
    ip: str,
    request_id: UUID,
    review_dispatch_enabled: bool,
    wake: task_wake.Wake,
) -> IssuedToken | TokenRefused | Refusal:
    async with request_transaction(factory) as db:
        instance_id = await _instance_id(db)
        if isinstance(form, AuthorizationCodeTokenForm):
            outcome = await user_daemon.exchange_authorization_code(
                db,
                instance_id=instance_id,
                code=form.code,
                redirect_uri=form.redirect_uri,
                code_verifier=form.code_verifier,
                ip=ip,
            )
        else:
            outcome = await user_daemon.exchange_device_code(
                db,
                instance_id=instance_id,
                device_code=form.device_code,
                ip=ip,
            )
        if isinstance(outcome, IssuedToken):
            previous = await _end_previous_device_work(db, outcome) if outcome.replaced else None
            audit.record_daemon_connection(
                db,
                event=audit.AuditEvent.DAEMON_REPLACED if outcome.replaced else audit.AuditEvent.DAEMON_APPROVED,
                actor_id=outcome.owner_id,
                actor_role=outcome.actor_role,
                subject_id=user_daemon.device_subject_id(outcome.owner_id, outcome.device_id),
                request_id=request_id,
                at=outcome.exchanged_at,
            )
            await environment.publish_view(
                db,
                outcome.owner_id,
                now=outcome.exchanged_at,
                review_dispatch_enabled=review_dispatch_enabled,
                changes=previous,
                causes={'generation'},
            )
        woken = await task_wake.targets(db)
    wake(woken)
    return outcome


async def _end_previous_device_work(db: AsyncSession, issued: IssuedToken) -> launches.Changes:
    """End or hand over what the replaced PC held, and return what that changed on the screens."""
    owner_id, generation, now = issued.owner_id, issued.device_epoch, issued.exchanged_at
    stopped = await execution_work.stop_started(db, owner_id, generation=generation, now=now)
    await execution_work.release_started_occupancy(db, owner_id, generation=generation, now=now)
    returned = await execution_work.hand_over_unstarted(db, owner_id, generation=generation, now=now)
    await review_work.stop_started(db, owner_id, generation=generation, now=now)
    await review_work.hand_over_unstarted(db, owner_id, generation=generation, now=now)
    stopped.runs.extend(returned)
    stopped.work.update(dispatch.work_of(returned))
    return stopped


async def start_device(
    factory: SessionFactory,
    *,
    form: DeviceForm,
    ip: str,
    verification_uri: str,
) -> DeviceAuthorization | Refusal:
    async with request_transaction(factory) as db:
        refusal = await user_daemon.check_auth_rate_limit(db, now=daemon_control.now_utc(), ip=ip)
        if refusal is not None:
            return refusal
        return await user_daemon.start_device_code(
            db, pairing_id=form.registration_request_id, verification_uri=verification_uri
        )


async def reject_device(factory: SessionFactory, *, ip: str) -> Refusal:
    now = daemon_control.now_utc()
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


def device_response(outcome: DeviceAuthorization) -> dict[str, object]:
    return {
        'device_code': outcome.device_code,
        'user_code': outcome.user_code,
        'verification_uri': outcome.verification_uri,
        'expires_in': outcome.expires_in,
        'interval': outcome.interval,
    }
