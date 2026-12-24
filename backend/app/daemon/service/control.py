"""PC control message processing shared by HTTPS and WSS."""

from typing import TYPE_CHECKING

from backend.app.console.service import environment
from backend.app.daemon.domain.control import ControlClose, ControlPlainError, ControlReply
from backend.app.daemon.domain.errors import InvalidMessageError
from backend.app.daemon.schema.control import (
    EnvelopeParseError,
    HeartbeatBody,
    HelloBody,
    ParsedControlRequest,
    RawControlEnvelope,
    control_body_hash,
    is_token,
    parse_control_envelope,
    protocol_version_supported,
    validate_control_request,
)
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service.daemon import Refusal
from backend.common.daemon_contract import SERVER_CAPABILITIES, SUPPORTED_PROTOCOL_VERSION, format_contract_time
from backend.common.daemon_report import (
    HeartbeatReport,
    ProviderUsage,
    ReportedCapacity,
    ReportedModel,
    ReportedProvider,
    ReportedRole,
    Usage,
)
from backend.common.log import log
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from datetime import datetime

    from backend.app.daemon.domain.control import ControlOutcome, ControlTransport
    from backend.common.recent_requests import RecentRequests
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

_RETRYABLE = {
    'invalid_request': False,
    'conflict': False,
    'stale_epoch': False,
    'stale_dispatch': False,
    'spec_conflict': False,
    'result_conflict': False,
    'auth_expired': False,
    'incompatible_version': False,
    'capability_missing': False,
    'artifact_not_declared': False,
    'evidence_unavailable': False,
    'stale_session': False,
    'unavailable': True,
    'rate_limited': True,
}
_TASK_KEY_OPERATIONS = frozenset({
    'tasks.start',
    'tasks.cancel',
    'tasks.progress',
    'tasks.result',
    'artifacts.begin',
    'artifacts.chunk',
    'artifacts.finish',
    'artifacts.status',
    'artifacts.fail',
    'artifacts.read',
})


def _echo_session_id(envelope: RawControlEnvelope) -> str | None:
    if envelope.op == 'session.hello':
        return None
    value = envelope.raw.get('session_id')
    if isinstance(value, str) and is_token(value):
        return value
    return None


def _envelope_payload(envelope: RawControlEnvelope, *, session_id: str | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        'protocol_version': SUPPORTED_PROTOCOL_VERSION,
        'op': envelope.op,
        'request_id': envelope.request_id,
        'device_id': envelope.device_id,
        'device_epoch': envelope.device_epoch,
    }
    if session_id is not None:
        payload['session_id'] = session_id
    return payload


def _error_reply(
    envelope: RawControlEnvelope,
    code: str,
    *,
    session_id: str | None = None,
) -> ControlReply:
    payload = _envelope_payload(envelope, session_id=session_id)
    payload['ok'] = False
    payload['error'] = {'code': code, 'retryable': _RETRYABLE[code]}
    return ControlReply(payload)


def _ok_reply(
    envelope: RawControlEnvelope,
    body: dict[str, object],
    *,
    session_id: str | None = None,
) -> ControlReply:
    payload = _envelope_payload(envelope, session_id=session_id)
    payload['ok'] = True
    payload['body'] = body
    return ControlReply(payload, session_id=session_id)


def _envelope_error(transport: ControlTransport) -> ControlOutcome:
    if transport == 'ws':
        return ControlClose(1008)
    return ControlPlainError(400, 'invalid_request', False)


def _missing_credential(transport: ControlTransport) -> ControlOutcome:
    if transport == 'ws':
        return ControlClose(1008)
    return ControlPlainError(401, 'auth_expired', False)


def _check_credential(
    credential: user_daemon.ControlCredential,
    envelope: RawControlEnvelope,
    *,
    now: datetime,
) -> ControlReply | None:
    if now >= credential.credential_expires_at:
        return _error_reply(envelope, 'auth_expired', session_id=_echo_session_id(envelope))
    if credential.retired_at is not None:
        return _error_reply(envelope, 'stale_epoch', session_id=_echo_session_id(envelope))
    if envelope.device_id != credential.device_id or envelope.device_epoch != credential.epoch:
        return _error_reply(envelope, 'stale_epoch', session_id=_echo_session_id(envelope))
    return None


def _validated_request(envelope: RawControlEnvelope) -> ParsedControlRequest | None:
    try:
        return validate_control_request(envelope)
    except InvalidMessageError:
        return None


async def authenticate_websocket(
    factory: SessionFactory, *, token: object
) -> user_daemon.ControlCredential | ControlPlainError:
    """Reject a control WebSocket upgrade before accepting the connection, or return whose connection it is."""
    now = user_daemon.now_utc()
    async with request_transaction(factory) as db:
        credential = await user_daemon.resolve_control_credential(db, token)
        if credential is None or now >= credential.credential_expires_at:
            return ControlPlainError(401, 'auth_expired', False)
        if credential.retired_at is not None:
            return ControlPlainError(401, 'stale_epoch', False)
    return credential


async def registration_ended(factory: SessionFactory, credential: user_daemon.ControlCredential) -> bool:
    """Whether the registration behind an open connection was replaced or disconnected."""
    try:
        async with request_transaction(factory) as db:
            return await user_daemon.registration_retired(db, credential.owner_id, credential.epoch)
    except Exception as exc:
        # The next check decides; until then every frame is still judged against the database.
        log.warning('A control connection check will be retried: {}', type(exc).__name__)
        return False


async def _handle_http_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    now: datetime,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    async with request_transaction(factory) as db:
        credential = await user_daemon.resolve_control_credential(db, token)
        if credential is None:
            return ControlPlainError(401, 'auth_expired', False)
        try:
            envelope = parse_control_envelope(raw)
        except EnvelopeParseError:
            if now >= credential.credential_expires_at:
                return ControlPlainError(401, 'auth_expired', False)
            if credential.retired_at is not None:
                return ControlPlainError(401, 'stale_epoch', False)
            return ControlPlainError(400, 'invalid_request', False)
        error = _check_credential(credential, envelope, now=now)
        if error is not None:
            return error
        if envelope.op == 'session.hello':
            return await _handle_hello(
                db, envelope=envelope, token=token, memory=memory, review_dispatch_enabled=review_dispatch_enabled
            )
        return await _handle_operation(
            db,
            envelope=envelope,
            token=token,
            credential=credential,
            memory=memory,
            review_dispatch_enabled=review_dispatch_enabled,
        )


async def _handle_ws_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    now: datetime,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    try:
        envelope = parse_control_envelope(raw)
    except EnvelopeParseError:
        return _envelope_error('ws')
    async with request_transaction(factory) as db:
        credential = await user_daemon.resolve_control_credential(db, token)
        if credential is None:
            return _missing_credential('ws')
        error = _check_credential(credential, envelope, now=now)
        if error is not None:
            return error
        if envelope.op == 'session.hello':
            return await _handle_hello(
                db, envelope=envelope, token=token, memory=memory, review_dispatch_enabled=review_dispatch_enabled
            )
        return await _handle_operation(
            db,
            envelope=envelope,
            token=token,
            credential=credential,
            memory=memory,
            review_dispatch_enabled=review_dispatch_enabled,
        )


async def handle_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    transport: ControlTransport,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    """Apply the control processing order to one request frame or POST body."""
    now = user_daemon.now_utc()
    handle = _handle_http_message if transport == 'http' else _handle_ws_message
    return await handle(
        factory, token=token, raw=raw, memory=memory, now=now, review_dispatch_enabled=review_dispatch_enabled
    )


async def close_session(
    factory: SessionFactory, *, token: object, session_id: str, review_dispatch_enabled: bool
) -> None:
    """Apply a normally closed WebSocket to the session it served."""
    # The connection is already gone, so nobody is left to answer: a failure only leaves the signal to go stale.
    try:
        async with request_transaction(factory) as db:
            owner_id = await user_daemon.close_control_session(db, token=token, session_id=session_id)
            if owner_id is not None:
                await environment.publish_view(
                    db, owner_id, now=user_daemon.now_utc(), review_dispatch_enabled=review_dispatch_enabled
                )
    except Exception as exc:
        log.warning('A closed control connection was not recorded: {}', type(exc).__name__)


async def _handle_hello(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    memory: RecentRequests,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    locked = await user_daemon.lock_control_credential(
        db,
        token=token,
        device_id=envelope.device_id,
        device_epoch=envelope.device_epoch,
    )
    if locked is None:
        return ControlPlainError(401, 'auth_expired', False)
    if isinstance(locked, Refusal):
        return _error_reply(envelope, locked.code)
    if not protocol_version_supported(envelope.protocol_version):
        await user_daemon.mark_protocol_update_required(db, locked)
        await environment.publish_view(
            db, locked.owner_id, now=locked.now, review_dispatch_enabled=review_dispatch_enabled
        )
        return _error_reply(envelope, 'incompatible_version')
    request = _validated_request(envelope)
    if request is None:
        return _error_reply(envelope, 'invalid_request')
    assert request.op == 'session.hello'
    hello = request.body
    assert isinstance(hello, HelloBody)
    body_raw = envelope.raw['body']
    digest = control_body_hash(body_raw)
    current = await user_daemon.read_control_session(db, locked.owner_id, locked.epoch)
    if (
        current is not None
        and current.closed_at is None
        and memory.conflict(current.session_id, request.request_id, digest)
    ):
        return _error_reply(envelope, 'conflict')
    offered = [capability for capability in SERVER_CAPABILITIES if capability in hello.capabilities]
    compatible = 'exec' in offered
    reason = None if compatible else 'capability_missing'
    session_id = user_daemon.new_session_secret()
    await user_daemon.start_control_session(
        db,
        locked,
        session_id=session_id,
        daemon_version=hello.daemon_version,
        capabilities=offered,
        compatible=compatible,
        now=locked.now,
    )
    await environment.publish_view(db, locked.owner_id, now=locked.now, review_dispatch_enabled=review_dispatch_enabled)
    memory.start_session(session_id, request.request_id, digest)
    body: dict[str, object] = {
        'protocol_version': SUPPORTED_PROTOCOL_VERSION,
        'compatible': compatible,
        'reason': reason,
        'session_id': session_id,
        'server_time': format_contract_time(locked.now),
        'capabilities': list(SERVER_CAPABILITIES),
    }
    return ControlReply(_ok_reply(envelope, body).payload, session_id=session_id)


async def _handle_operation(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    credential: user_daemon.ControlCredential,
    memory: RecentRequests,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    session_id = _echo_session_id(envelope)
    request = _validated_request(envelope)
    if request is None:
        return _error_reply(envelope, 'invalid_request', session_id=session_id)
    session = await user_daemon.read_control_session(db, credential.owner_id, credential.epoch)
    # A closed WebSocket does not end the session: the daemon may carry on over HTTPS until it negotiates again.
    if session is None or request.session_id is None or session.session_id != request.session_id:
        return _error_reply(envelope, 'stale_session', session_id=request.session_id)
    if request.op.startswith('artifacts.') and 'artifacts' not in session.capabilities:
        return _error_reply(envelope, 'capability_missing', session_id=request.session_id)
    if request.op in _TASK_KEY_OPERATIONS:
        return _error_reply(envelope, 'stale_dispatch', session_id=request.session_id)
    body_raw = envelope.raw['body']
    digest = control_body_hash(body_raw)
    if memory.conflict(request.session_id, request.request_id, digest):
        return _error_reply(envelope, 'conflict', session_id=request.session_id)
    memory.record(request.session_id, request.request_id, digest)
    if request.op == 'session.heartbeat':
        heartbeat = request.body
        assert isinstance(heartbeat, HeartbeatBody)
        return await _handle_heartbeat(
            db,
            envelope=envelope,
            token=token,
            session_id=request.session_id,
            heartbeat=heartbeat,
            review_dispatch_enabled=review_dispatch_enabled,
        )
    if request.op == 'tasks.claim':
        return _ok_reply(envelope, {'assignments': [], 'missing': []}, session_id=request.session_id)
    if request.op == 'tasks.reconcile':
        return _ok_reply(envelope, {'decisions': [], 'missing': []}, session_id=request.session_id)
    return _error_reply(envelope, 'invalid_request', session_id=request.session_id)


async def _handle_heartbeat(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    session_id: str,
    heartbeat: HeartbeatBody,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    receipt = await user_daemon.record_heartbeat(
        db,
        token=token,
        device_id=envelope.device_id,
        device_epoch=envelope.device_epoch,
        session_id=session_id,
        report=_heartbeat_report(heartbeat),
    )
    if receipt is None:
        return ControlPlainError(401, 'auth_expired', False)
    if isinstance(receipt, Refusal):
        return _error_reply(envelope, receipt.code, session_id=session_id)
    if receipt.stored:
        await environment.publish_view(
            db, receipt.owner_id, now=receipt.received_at, review_dispatch_enabled=review_dispatch_enabled
        )
    body: dict[str, object] = {
        'heartbeat_seq': heartbeat.heartbeat_seq,
        'accepted': receipt.accepted,
        'server_time': format_contract_time(receipt.received_at),
    }
    return _ok_reply(envelope, body, session_id=session_id)


def _heartbeat_report(heartbeat: HeartbeatBody) -> HeartbeatReport:
    return HeartbeatReport(
        heartbeat_seq=heartbeat.heartbeat_seq,
        observed_at=heartbeat.observed_at,
        isolation_ready=heartbeat.isolation.ready,
        isolation_reason=heartbeat.isolation.reason,
        isolation_observed_at=heartbeat.isolation_observed_at,
        providers=tuple(
            ReportedProvider(
                provider=provider.provider,
                installed=provider.installed,
                version=provider.version,
                login=provider.login,
                observed_at=provider.observed_at,
                reason=provider.reason,
                models=tuple(
                    ReportedModel(
                        id=model.id,
                        roles=tuple(model.roles),
                        efforts=tuple(model.efforts),
                        default_effort=model.default_effort,
                    )
                    for model in provider.models
                ),
                roles=tuple(ReportedRole(role.role, role.ready, role.reason) for role in provider.roles),
            )
            for provider in heartbeat.providers
        ),
        capacity=ReportedCapacity(
            pc=Usage(heartbeat.capacity.pc.used, heartbeat.capacity.pc.limit),
            providers=tuple(
                ProviderUsage(usage.provider, usage.used, usage.limit) for usage in heartbeat.capacity.providers
            ),
        ),
    )
