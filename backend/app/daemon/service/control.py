import base64
import operator

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import ValidationError

from backend.app.console.service import (
    environment,
    run_actions,
    task_artifacts,
    task_claims,
    task_evidence,
    task_launches,
    task_wake,
)
from backend.app.daemon.domain.control import ControlClose, ControlPlainError, ControlReply, choose_updates
from backend.app.daemon.domain.errors import InvalidMessageError
from backend.app.daemon.schema.control import (
    ArtifactKey,
    BeginBody,
    ChunkBody,
    ClaimBody,
    ControlMessage,
    EnvelopeParseError,
    ExecOutput,
    FailBody,
    FinishBody,
    HeartbeatBody,
    HelloBody,
    ParsedControlRequest,
    ProgressBody,
    RawControlEnvelope,
    ReadBody,
    ReconcileBody,
    ResultBody,
    StartBody,
    control_body_hash,
    is_token,
    parse_control_envelope,
    protocol_version_supported,
    validate_control_request,
)
from backend.app.daemon.service import artifact_finish, evidence_read
from backend.app.execution.service import device_work as execution_work
from backend.app.execution.service import launches as execution_launches
from backend.app.execution.service import results as execution_results
from backend.app.user.service import daemon_control
from backend.app.user.service.daemon import Refusal
from backend.common.daemon_contract import (
    SERVER_CAPABILITIES,
    SUPPORTED_PROTOCOL_VERSION,
    TERMINATION_UPDATES_PER_RECONCILE,
    format_contract_time,
)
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
from backend.common.recent_requests import AdmittedRequests
from backend.database.db import request_transaction
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from mypy_boto3_s3 import S3Client

    from backend.app.daemon.domain.control import ControlOutcome, ControlTransport
    from backend.app.user.service.daemon_control import LockedControlCredential
    from backend.common.control_connections import CancelNotice, WakeTarget
    from backend.common.recent_requests import RecentRequests
    from backend.core.evidence_reads import EvidenceReads
    from backend.core.evidence_uploads import EvidenceUploads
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
# Operations on offers must serialize with web actions for the same owner.
_LOCKED_OPERATIONS = frozenset({
    'tasks.claim',
    'tasks.start',
    'tasks.reconcile',
    'tasks.progress',
    'tasks.result',
    'artifacts.begin',
    'artifacts.chunk',
    'artifacts.finish',
    'artifacts.status',
    'artifacts.fail',
    'artifacts.read',
})
# Not served yet, so refuse them as stale_dispatch. Decide on owner locking when adding a handler.
_UNSERVED_OPERATIONS = frozenset({'tasks.cancel'})


@dataclass(frozen=True, slots=True)
class _Server:
    review_dispatch_enabled: bool
    person_tc_limit: int
    uploads: EvidenceUploads
    upload_client: S3Client | None
    reads: EvidenceReads
    bucket: str
    wake: task_wake.Wake


class _FinishReadyError(Exception):
    # Unwind the precheck transaction before waiting for a finish slot or calling S3.

    def __init__(self, plan: task_artifacts.FinishPlan, envelope: RawControlEnvelope, session_id: str) -> None:
        super().__init__()
        self.plan = plan
        self.envelope = envelope
        self.session_id = session_id


class _ReadReadyError(Exception):
    # Unwind the authorization transaction before reading from storage.

    def __init__(self, plan: evidence_read.Plan, envelope: RawControlEnvelope, session_id: str) -> None:
        super().__init__()
        self.plan = plan
        self.envelope = envelope
        self.session_id = session_id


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


def _check_credential(
    credential: daemon_control.ControlCredential,
    envelope: RawControlEnvelope,
    *,
    now: datetime,
) -> ControlReply | None:
    code = credential.fault(now)
    if code is None and (envelope.device_id, envelope.device_epoch) != (credential.device_id, credential.epoch):
        code = 'stale_epoch'
    if code is None:
        return None
    return _error_reply(envelope, code, session_id=_echo_session_id(envelope))


def _validated_request(envelope: RawControlEnvelope) -> ParsedControlRequest | None:
    try:
        return validate_control_request(envelope)
    except InvalidMessageError:
        return None


async def authenticate_websocket(
    factory: SessionFactory, *, token: object
) -> daemon_control.ControlCredential | ControlPlainError:
    # Refuse before the upgrade so the server can send an HTTP denial when ASGI supports it.
    now = daemon_control.now_utc()
    async with request_transaction(factory) as db:
        credential = await daemon_control.resolve_control_credential(db, token)
        if credential is None:
            return ControlPlainError(401, 'auth_expired', False)
        if fault := credential.fault(now):
            return ControlPlainError(401, fault, False)
    return credential


async def accept_cancel_ack(factory: SessionFactory, *, token: object, notice: CancelNotice) -> None:
    # An acknowledgement is one-way, so a failure here has no reply channel.
    try:
        await run_actions.acknowledge_cancel(factory, token=token, notice=notice)
    except Exception as exc:
        log.warning('A tasks.cancel acknowledgement was not applied: {}', type(exc).__name__)


async def _handle_envelope(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    credential: daemon_control.ControlCredential,
    memory: RecentRequests,
    now: datetime,
    server: _Server,
) -> ControlOutcome:
    error = _check_credential(credential, envelope, now=now)
    if error is not None:
        return error
    if envelope.op == 'session.hello':
        return await _handle_hello(
            db,
            envelope=envelope,
            token=token,
            memory=memory,
            review_dispatch_enabled=server.review_dispatch_enabled,
        )
    return await _handle_operation(
        db,
        envelope=envelope,
        token=token,
        credential=credential,
        memory=memory,
        server=server,
    )


async def _wake_targets(db: AsyncSession, envelope: RawControlEnvelope) -> list[WakeTarget]:
    # A PC that is claiming is already asking for work.
    return [] if envelope.op == 'tasks.claim' else await task_wake.targets(db)


async def _handle_http_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    now: datetime,
    server: _Server,
) -> ControlOutcome:
    async with request_transaction(factory) as db:
        credential = await daemon_control.resolve_control_credential(db, token)
        if credential is None:
            return ControlPlainError(401, 'auth_expired', False)
        try:
            envelope = parse_control_envelope(raw)
        except EnvelopeParseError:
            if fault := credential.fault(now):
                return ControlPlainError(401, fault, False)
            return ControlPlainError(400, 'invalid_request', False)
        outcome = await _handle_envelope(
            db,
            envelope=envelope,
            token=token,
            credential=credential,
            memory=memory,
            now=now,
            server=server,
        )
        woken = await _wake_targets(db, envelope)
    server.wake(woken)
    return outcome


async def _handle_ws_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    now: datetime,
    server: _Server,
) -> ControlOutcome:
    try:
        envelope = parse_control_envelope(raw)
    except EnvelopeParseError:
        return ControlClose(1008)
    async with request_transaction(factory) as db:
        credential = await daemon_control.resolve_control_credential(db, token)
        if credential is None:
            return ControlClose(1008)
        outcome = await _handle_envelope(
            db,
            envelope=envelope,
            token=token,
            credential=credential,
            memory=memory,
            now=now,
            server=server,
        )
        woken = await _wake_targets(db, envelope)
    server.wake(woken)
    return outcome


async def handle_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    transport: ControlTransport,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    reads: EvidenceReads,
    bucket: str,
    wake: task_wake.Wake,
) -> ControlOutcome:
    handle = _handle_http_message if transport == 'http' else _handle_ws_message
    server = _Server(review_dispatch_enabled, person_tc_limit, uploads, upload_client, reads, bucket, wake)

    async def prepare(memory: AdmittedRequests) -> ControlOutcome | _FinishReadyError | _ReadReadyError:
        try:
            return await handle(
                factory, token=token, raw=raw, memory=memory, now=daemon_control.now_utc(), server=server
            )
        except (_FinishReadyError, _ReadReadyError) as deferred:
            return deferred

    # Publishing a request hash before commit would let a rollback cause a false replay conflict.
    admitted = AdmittedRequests(memory)
    outcome = await prepare(admitted)
    if isinstance(outcome, _FinishReadyError):
        # A previous finish can settle this replay while it waits for the slot. Repeat the precheck after waiting.
        queued = uploads.finish_slot.locked()
        async with uploads.finish_slot:
            if queued:
                admitted = AdmittedRequests(memory)
                outcome = await prepare(admitted)
            if isinstance(outcome, _FinishReadyError):
                outcome = await run_to_completion(_finish_after_precheck(factory, outcome, token=token, server=server))
    if isinstance(outcome, _ReadReadyError):
        outcome = await _read_after_precheck(factory, outcome, token=token, server=server)
    admitted.keep()
    return outcome


async def _read_after_precheck(
    factory: SessionFactory, ready: _ReadReadyError, *, token: object, server: _Server
) -> ControlOutcome:
    envelope = ready.envelope
    result = await evidence_read.complete(
        factory,
        ready.plan,
        connection=evidence_read.Connection(token, envelope.device_id, envelope.device_epoch, ready.session_id),
        reads=server.reads,
        client=server.upload_client,
        bucket=server.bucket,
    )
    if isinstance(result, ControlPlainError):
        return result
    if isinstance(result, str):
        return _error_reply(envelope, result, session_id=ready.session_id)
    request = ready.plan.request
    body: dict[str, object] = {
        'evidence_ref': request.evidence_ref,
        'index': request.index,
        'size_bytes': result.size,
        'data_base64': base64.b64encode(result.data).decode('ascii'),
        'last': result.last,
    }
    return _ok_reply(envelope, body, session_id=ready.session_id)


async def _finish_after_precheck(
    factory: SessionFactory, ready: _FinishReadyError, *, token: object, server: _Server
) -> ControlOutcome:
    outcome = await artifact_finish.complete(
        factory,
        ready.plan,
        token=token,
        device_id=ready.envelope.device_id,
        device_epoch=ready.envelope.device_epoch,
        uploads=server.uploads,
        upload_client=server.upload_client,
        bucket=server.bucket,
    )
    return _artifact_reply(ready.envelope, outcome, ready.session_id)


async def close_session(
    factory: SessionFactory, *, token: object, session_id: str, review_dispatch_enabled: bool
) -> None:
    # The socket is already closed. If recording the close fails, the heartbeat will eventually go stale.
    try:
        async with request_transaction(factory) as db:
            owner_id = await daemon_control.close_control_session(db, token=token, session_id=session_id)
            if owner_id is not None:
                await environment.publish_view(
                    db, owner_id, now=daemon_control.now_utc(), review_dispatch_enabled=review_dispatch_enabled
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
    locked = await daemon_control.lock_control_credential(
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
        await daemon_control.mark_protocol_update_required(db, locked)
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
    current = await daemon_control.read_control_session(db, locked.owner_id, locked.epoch)
    if (
        current is not None
        and current.closed_at is None
        and memory.conflict(current.session_id, request.request_id, digest)
    ):
        return _error_reply(envelope, 'conflict')
    offered = [capability for capability in SERVER_CAPABILITIES if capability in hello.capabilities]
    compatible = 'exec' in offered
    reason = None if compatible else 'capability_missing'
    session_id = daemon_control.new_session_secret()
    await daemon_control.start_control_session(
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


async def _admit(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    request: ParsedControlRequest,
    owner_id: UUID,
    epoch: int,
    memory: RecentRequests,
) -> daemon_control.SessionSnapshot | ControlReply:
    session = await daemon_control.read_control_session(db, owner_id, epoch)
    # Closing the WebSocket leaves the session usable over HTTPS until the next negotiation.
    if session is None or request.session_id is None or session.session_id != request.session_id:
        return _error_reply(envelope, 'stale_session', session_id=request.session_id)
    if request.op.startswith('artifacts.') and 'artifacts' not in session.capabilities:
        return _error_reply(envelope, 'capability_missing', session_id=request.session_id)
    if request.op in _UNSERVED_OPERATIONS:
        return _error_reply(envelope, 'stale_dispatch', session_id=request.session_id)
    digest = control_body_hash(envelope.raw['body'])
    if memory.conflict(request.session_id, request.request_id, digest):
        return _error_reply(envelope, 'conflict', session_id=request.session_id)
    memory.record(request.session_id, request.request_id, digest)
    return session


async def _handle_operation(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    credential: daemon_control.ControlCredential,
    memory: RecentRequests,
    server: _Server,
) -> ControlOutcome:
    session_id = _echo_session_id(envelope)
    request = _validated_request(envelope)
    if request is None:
        return _error_reply(envelope, 'invalid_request', session_id=session_id)
    if request.op in _LOCKED_OPERATIONS:
        return await _handle_task(
            db,
            envelope=envelope,
            token=token,
            request=request,
            memory=memory,
            server=server,
        )
    admitted = await _admit(
        db, envelope=envelope, request=request, owner_id=credential.owner_id, epoch=credential.epoch, memory=memory
    )
    if isinstance(admitted, ControlReply):
        return admitted
    if request.op == 'session.heartbeat':
        heartbeat = request.body
        assert isinstance(heartbeat, HeartbeatBody)
        return await _handle_heartbeat(
            db,
            envelope=envelope,
            token=token,
            session_id=admitted.session_id,
            heartbeat=heartbeat,
            review_dispatch_enabled=server.review_dispatch_enabled,
        )
    return _error_reply(envelope, 'invalid_request', session_id=request.session_id)


async def _handle_task(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    request: ParsedControlRequest,
    memory: RecentRequests,
    server: _Server,
) -> ControlOutcome:
    # Lock before admission because a concurrent web action can replace this PC.
    locked = await daemon_control.lock_control_credential(
        db, token=token, device_id=envelope.device_id, device_epoch=envelope.device_epoch
    )
    if locked is None:
        return ControlPlainError(401, 'auth_expired', False)
    if isinstance(locked, Refusal):
        return _error_reply(envelope, locked.code, session_id=request.session_id)
    admitted = await _admit(
        db, envelope=envelope, request=request, owner_id=locked.owner_id, epoch=locked.epoch, memory=memory
    )
    if isinstance(admitted, ControlReply):
        return admitted
    body = request.body
    if isinstance(body, ClaimBody):
        return await _handle_claim(
            db,
            envelope=envelope,
            locked=locked,
            session=admitted,
            claim=body,
            review_dispatch_enabled=server.review_dispatch_enabled,
            person_tc_limit=server.person_tc_limit,
        )
    if isinstance(body, StartBody):
        return await _handle_start(db, envelope=envelope, locked=locked, session=admitted, start=body)
    if isinstance(body, ReconcileBody):
        return await _handle_reconcile(db, envelope=envelope, locked=locked, session=admitted, held=body)
    if isinstance(body, ProgressBody):
        return await _handle_progress(db, envelope=envelope, locked=locked, session=admitted, progress=body)
    if isinstance(body, ResultBody):
        return await _handle_result(db, envelope=envelope, locked=locked, session=admitted, result=body)
    if isinstance(body, ReadBody):
        return await _handle_read(db, envelope=envelope, locked=locked, session=admitted, body=body)
    return await _handle_artifact_task(
        db, envelope=envelope, locked=locked, session=admitted, body=body, uploads=server.uploads
    )


async def _handle_read(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    body: ReadBody,
) -> ControlOutcome:
    key = task_launches.offer_key((body.task_id, body.attempt_id, body.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    request = task_evidence.ReadRequest(key, body.source_attempt.model_dump(), body.evidence_ref, body.index)
    grant = await task_evidence.authorize(db, locked.owner_id, locked.epoch, request)
    if isinstance(grant, str):
        return _error_reply(envelope, grant, session_id=session.session_id)
    raise _ReadReadyError(evidence_read.Plan(request, grant), envelope, session.session_id)


async def _handle_artifact_task(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    body: ControlMessage,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    assert isinstance(body, BeginBody | ChunkBody | ArtifactKey | FailBody | FinishBody)
    key = task_launches.offer_key((body.task_id, body.attempt_id, body.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    offer = (db, locked.owner_id, locked.epoch, key)
    match body:
        case BeginBody():
            outcome = await task_artifacts.begin(
                *offer,
                artifact_id=body.artifact_id,
                upload_id=body.upload_id,
                size_bytes=body.size_bytes,
                uploads=uploads,
                now=locked.now,
            )
        case ChunkBody():
            outcome = await task_artifacts.chunk(
                *offer,
                artifact_id=body.artifact_id,
                upload_id=body.upload_id,
                index=body.index,
                data=base64.b64decode(body.data_base64),
                uploads=uploads,
                now=locked.now,
            )
        case ArtifactKey():
            outcome = await task_artifacts.status(*offer, artifact_id=body.artifact_id, uploads=uploads)
        case FailBody():
            outcome = await task_artifacts.fail(
                *offer, artifact_id=body.artifact_id, reason=body.reason, uploads=uploads, now=locked.now
            )
        case FinishBody():
            precheck = await task_artifacts.finish_precheck(
                *offer, artifact_id=body.artifact_id, upload_id=body.upload_id, uploads=uploads, now=locked.now
            )
            if not isinstance(precheck, task_artifacts.Outcome):
                raise _FinishReadyError(precheck, envelope, session.session_id)
            outcome = precheck
    return _artifact_reply(envelope, outcome, session.session_id)


async def _handle_claim(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    claim: ClaimBody,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
) -> ControlOutcome:
    offer = None
    # A PC without execution capability may still need to reconcile existing work.
    if 'exec' in session.capabilities:
        offer = await task_claims.claim(
            db,
            locked.owner_id,
            locked.epoch,
            # Reconcile held tasks before offering new ones to avoid overcommitting the PC.
            limit=claim.limit if session.reconciled else 0,
            held=claim.held_task_ids,
            person_limit=person_tc_limit,
            review_dispatch_enabled=review_dispatch_enabled,
            now=locked.now,
        )
    missing = await task_launches.started_elsewhere(db, locked.owner_id, locked.epoch, held_ids=claim.held_task_ids)
    return _ok_reply(envelope, _claim_result(offer, missing), session_id=session.session_id)


def _claim_result(offer: task_claims.Offer | None, missing: list[task_launches.Missing]) -> dict[str, object]:
    assignments: list[dict[str, object]] = []
    if offer is not None:
        assignments.append({
            'task_id': str(offer.job_id),
            'attempt_id': str(offer.attempt_id),
            'dispatch_gen': offer.assignment_no,
            'job_spec': offer.spec,
        })
    return {'assignments': assignments, 'missing': [_missing_task(item) for item in missing]}


def _missing_task(item: task_launches.Missing) -> dict[str, object]:
    return {
        'task_id': str(item.key.job_id),
        'attempt_id': str(item.key.attempt_id),
        'dispatch_gen': item.key.assignment_no,
        'start_decision': item.start_decision,
    }


async def _handle_start(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    start: StartBody,
) -> ControlOutcome:
    outcome = await task_launches.start(
        db,
        locked.owner_id,
        locked.epoch,
        (start.task_id, start.attempt_id, start.dispatch_gen),
        request_id=envelope.request_id,
        fingerprint=start.spec_fingerprint,
        capable='exec' in session.capabilities,
        now=locked.now,
    )
    if outcome in ('stale_dispatch', 'spec_conflict'):
        return _error_reply(envelope, outcome, session_id=session.session_id)
    body: dict[str, object] = {'granted': True} if outcome == 'granted' else {'granted': False, 'reason': outcome}
    return _ok_reply(envelope, body, session_id=session.session_id)


async def _handle_reconcile(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    held: ReconcileBody,
) -> ControlOutcome:
    candidates = [
        (key, item)
        for item in held.termination_updates or ()
        if (key := task_launches.offer_key((item.task_id, item.attempt_id, item.dispatch_gen))) is not None
    ]
    selected = choose_updates(
        candidates,
        identity=operator.itemgetter(0),
        limit=TERMINATION_UPDATES_PER_RECONCILE,
    )
    updates = [
        execution_launches.TerminationUpdate(key=key, result_seq=item.result_seq, observed_at=item.observed_at)
        for key, item in selected
    ]
    decisions, missing = await task_launches.reconcile(
        db,
        locked.owner_id,
        locked.epoch,
        [(task.task_id, task.attempt_id, task.dispatch_gen) for task in held.held],
        held_ids=held.held_task_ids,
        updates=updates,
        now=locked.now,
    )
    await daemon_control.mark_reconciled(db, locked.owner_id, locked.epoch, now=locked.now)
    body: dict[str, object] = {
        'decisions': [
            {
                'task_id': str(item.key.job_id),
                'attempt_id': str(item.key.attempt_id),
                'dispatch_gen': item.key.assignment_no,
                'start_request_id': item.start_request_id,
                'start_decision': item.start_decision,
                'cancel_requested': item.cancel_requested,
                'accepted_result_seq': item.accepted_result_seq,
            }
            | ({'resolved': True} if item.resolved else {})
            | ({'termination_update_accepted': True} if item.termination_update_accepted else {})
            for item in decisions
        ],
        'missing': [_missing_task(item) for item in missing],
    }
    return _ok_reply(envelope, body, session_id=session.session_id)


def _accepted(message: ProgressBody | ResultBody) -> dict[str, object]:
    return {
        'task_id': message.task_id,
        'attempt_id': message.attempt_id,
        'dispatch_gen': message.dispatch_gen,
        'seq': message.seq,
    }


async def _handle_progress(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    progress: ProgressBody,
) -> ControlOutcome:
    outcome = await task_launches.report_progress(
        db,
        locked.owner_id,
        locked.epoch,
        (progress.task_id, progress.attempt_id, progress.dispatch_gen),
        execution_launches.ProgressReport(
            seq=progress.seq,
            digest=control_body_hash(envelope.raw['body']),
            state=progress.state,
            started_at=progress.started_at,
            wait_reason=progress.wait_reason,
        ),
        now=locked.now,
    )
    if outcome != 'accepted':
        return _error_reply(envelope, outcome, session_id=session.session_id)
    return _ok_reply(envelope, _accepted(progress), session_id=session.session_id)


def _exec_output(output: dict[str, object]) -> execution_results.Output | None:
    # Validation errors can include secrets from the submitted output.
    try:
        parsed = ExecOutput.model_validate(output)
    except ValidationError:
        return None
    return execution_results.Output(
        verdict=parsed.verdict,
        summary=parsed.summary,
        steps=tuple(
            execution_results.Step(
                step_id=step.step_id,
                status=step.status,
                observed=step.observed,
                evidence_kinds=tuple(step.evidence_kinds),
                artifact_ids=tuple(step.artifact_ids),
            )
            for step in parsed.steps
        ),
    )


async def _handle_result(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: daemon_control.SessionSnapshot,
    result: ResultBody,
) -> ControlOutcome:
    body_raw = envelope.raw['body']
    outcome = await task_launches.take_end(
        db,
        locked.owner_id,
        locked.epoch,
        (result.task_id, result.attempt_id, result.dispatch_gen),
        execution_launches.EndReport(
            role=result.role,
            producer=result.producer,
            state=result.state,
            termination=result.termination,
            reason=result.reason,
            seq=result.seq,
            digest=control_body_hash(body_raw),
            body=body_raw,
            started_at=result.started_at,
            observed_at=result.observed_at,
            observed_model=result.observed_model,
            applied_config_version=result.applied_config_version,
            output=_exec_output(result.output),
        ),
        now=locked.now,
    )
    if outcome != 'accepted':
        return _error_reply(envelope, outcome, session_id=session.session_id)
    return _ok_reply(envelope, _accepted(result), session_id=session.session_id)


def _artifact_reply(envelope: RawControlEnvelope, outcome: task_artifacts.Outcome, session_id: str) -> ControlOutcome:
    if outcome.error is not None:
        return _error_reply(envelope, outcome.error, session_id=session_id)
    assert outcome.body is not None
    return _ok_reply(envelope, outcome.body, session_id=session_id)


async def _handle_heartbeat(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    session_id: str,
    heartbeat: HeartbeatBody,
    review_dispatch_enabled: bool,
) -> ControlOutcome:
    receipt = await daemon_control.record_heartbeat(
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
        # The first entry of a provider is the one the console reads.
        used: dict[str, int] = {usage.provider: usage.used for usage in reversed(heartbeat.capacity.providers)}
        await execution_work.take_capacity(
            db, receipt.owner_id, used, observed_at=heartbeat.observed_at, received_at=receipt.received_at
        )
        await environment.publish_view(
            db,
            receipt.owner_id,
            now=receipt.received_at,
            review_dispatch_enabled=review_dispatch_enabled,
            heartbeat=receipt,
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
