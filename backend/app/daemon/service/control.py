"""PC control message processing shared by HTTPS and WSS."""

import asyncio
import base64

from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import ValidationError

from backend.app.console.service import environment, task_artifacts, task_claims, task_launches
from backend.app.daemon.domain.control import ControlClose, ControlPlainError, ControlReply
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
    ReconcileBody,
    ResultBody,
    StartBody,
    control_body_hash,
    is_token,
    parse_control_envelope,
    protocol_version_supported,
    validate_control_request,
)
from backend.app.execution.service import launches as execution_launches
from backend.app.execution.service import results as execution_results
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
from backend.common.recent_requests import AdmittedRequests
from backend.core import storage
from backend.database.db import request_transaction, session_transaction
from backend.database.errors import is_refused_by_server
from backend.database.rollback_cleanup import undo_if_rolled_back
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from datetime import datetime

    from mypy_boto3_s3 import S3Client

    from backend.app.daemon.domain.control import ControlOutcome, ControlTransport
    from backend.app.execution.service.launches import Key
    from backend.app.user.service.daemon import LockedControlCredential
    from backend.common.recent_requests import RecentRequests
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
# What names an offer the server acts on for the PC, and so must be serialized with everything done for the person.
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
})
# Nothing of these is received yet, so no offer they name is open to them.
_UNSERVED_OPERATIONS = frozenset({'tasks.cancel', 'artifacts.read'})


class _FinishReadyError(Exception):
    """A finish left its precheck transaction to do its external work without one."""

    def __init__(self, plan: task_artifacts.FinishPlan, envelope: RawControlEnvelope, session_id: str) -> None:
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
    credential: user_daemon.ControlCredential,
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


async def authenticate_websocket(factory: SessionFactory, *, token: object) -> ControlPlainError | None:
    """Reject a control WebSocket upgrade before accepting the connection."""
    now = user_daemon.now_utc()
    async with request_transaction(factory) as db:
        credential = await user_daemon.resolve_control_credential(db, token)
        if credential is None:
            return ControlPlainError(401, 'auth_expired', False)
        if fault := credential.fault(now):
            return ControlPlainError(401, fault, False)
    return None


async def _handle_envelope(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    credential: user_daemon.ControlCredential,
    memory: RecentRequests,
    now: datetime,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> ControlOutcome:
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
        person_tc_limit=person_tc_limit,
        uploads=uploads,
        upload_client=upload_client,
        bucket=bucket,
    )


async def _handle_http_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    now: datetime,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> ControlOutcome:
    deferred: _FinishReadyError | None = None
    try:
        async with request_transaction(factory) as db:
            credential = await user_daemon.resolve_control_credential(db, token)
            if credential is None:
                return ControlPlainError(401, 'auth_expired', False)
            try:
                envelope = parse_control_envelope(raw)
            except EnvelopeParseError:
                if fault := credential.fault(now):
                    return ControlPlainError(401, fault, False)
                return ControlPlainError(400, 'invalid_request', False)
            return await _handle_envelope(
                db,
                envelope=envelope,
                token=token,
                credential=credential,
                memory=memory,
                now=now,
                review_dispatch_enabled=review_dispatch_enabled,
                person_tc_limit=person_tc_limit,
                uploads=uploads,
                upload_client=upload_client,
                bucket=bucket,
            )
    except _FinishReadyError as ready:
        deferred = ready
    return await run_to_completion(
        _finish_after_precheck(
            factory,
            deferred,
            token=token,
            uploads=uploads,
            upload_client=upload_client,
            bucket=bucket,
        )
    )


async def _handle_ws_message(
    factory: SessionFactory,
    *,
    token: object,
    raw: bytes,
    memory: RecentRequests,
    now: datetime,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> ControlOutcome:
    try:
        envelope = parse_control_envelope(raw)
    except EnvelopeParseError:
        return ControlClose(1008)
    deferred: _FinishReadyError | None = None
    try:
        async with request_transaction(factory) as db:
            credential = await user_daemon.resolve_control_credential(db, token)
            if credential is None:
                return ControlClose(1008)
            return await _handle_envelope(
                db,
                envelope=envelope,
                token=token,
                credential=credential,
                memory=memory,
                now=now,
                review_dispatch_enabled=review_dispatch_enabled,
                person_tc_limit=person_tc_limit,
                uploads=uploads,
                upload_client=upload_client,
                bucket=bucket,
            )
    except _FinishReadyError as ready:
        deferred = ready
    return await run_to_completion(
        _finish_after_precheck(
            factory,
            deferred,
            token=token,
            uploads=uploads,
            upload_client=upload_client,
            bucket=bucket,
        )
    )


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
    bucket: str,
) -> ControlOutcome:
    """Apply the control processing order to one request frame or POST body."""
    now = user_daemon.now_utc()
    handle = _handle_http_message if transport == 'http' else _handle_ws_message
    # A request is remembered only with what was committed for it.
    admitted = AdmittedRequests(memory)
    outcome = await handle(
        factory,
        token=token,
        raw=raw,
        memory=admitted,
        now=now,
        review_dispatch_enabled=review_dispatch_enabled,
        person_tc_limit=person_tc_limit,
        uploads=uploads,
        upload_client=upload_client,
        bucket=bucket,
    )
    admitted.keep()
    return outcome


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


async def _admit(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    request: ParsedControlRequest,
    owner_id: UUID,
    epoch: int,
    memory: RecentRequests,
) -> user_daemon.SessionSnapshot | ControlReply:
    """The current session when a request may be acted on, and otherwise the refusal to answer with."""
    session = await user_daemon.read_control_session(db, owner_id, epoch)
    # A closed WebSocket does not end the session: the daemon may carry on over HTTPS until it negotiates again.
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
    credential: user_daemon.ControlCredential,
    memory: RecentRequests,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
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
            review_dispatch_enabled=review_dispatch_enabled,
            person_tc_limit=person_tc_limit,
            uploads=uploads,
            upload_client=upload_client,
            bucket=bucket,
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
            review_dispatch_enabled=review_dispatch_enabled,
        )
    return _error_reply(envelope, 'invalid_request', session_id=request.session_id)


async def _handle_task(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    token: object,
    request: ParsedControlRequest,
    memory: RecentRequests,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> ControlOutcome:
    # What is done with offers is serialized with everything else done for the person, so the locks come before any
    # check.
    locked = await user_daemon.lock_control_credential(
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
            review_dispatch_enabled=review_dispatch_enabled,
            person_tc_limit=person_tc_limit,
        )
    if isinstance(body, StartBody):
        return await _handle_start(db, envelope=envelope, locked=locked, session=admitted, start=body)
    if isinstance(body, ReconcileBody):
        return await _handle_reconcile(db, envelope=envelope, locked=locked, session=admitted, held=body)
    if isinstance(body, ProgressBody):
        return await _handle_progress(db, envelope=envelope, locked=locked, session=admitted, progress=body)
    if isinstance(body, ResultBody):
        return await _handle_result(db, envelope=envelope, locked=locked, session=admitted, result=body)
    return await _handle_artifact_task(
        db, envelope=envelope, locked=locked, session=admitted, body=body, uploads=uploads
    )


async def _handle_artifact_task(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    body: ControlMessage,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    if isinstance(body, BeginBody):
        return await _handle_artifact_begin(
            db, envelope=envelope, locked=locked, session=session, begin=body, uploads=uploads
        )
    if isinstance(body, ChunkBody):
        return await _handle_artifact_chunk(
            db, envelope=envelope, locked=locked, session=session, chunk=body, uploads=uploads
        )
    if isinstance(body, ArtifactKey):
        return await _handle_artifact_status(
            db, envelope=envelope, locked=locked, session=session, key_body=body, uploads=uploads
        )
    if isinstance(body, FailBody):
        return await _handle_artifact_fail(
            db, envelope=envelope, locked=locked, session=session, fail=body, uploads=uploads
        )
    assert isinstance(body, FinishBody)
    return await _handle_artifact_finish_precheck(
        db, envelope=envelope, locked=locked, session=session, finish=body, uploads=uploads
    )


async def _handle_claim(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    claim: ClaimBody,
    review_dispatch_enabled: bool,
    person_tc_limit: int,
) -> ControlOutcome:
    offer = None
    # A session that negotiated no execution is kept only to compare what the PC holds.
    if 'exec' in session.capabilities:
        offer = await task_claims.claim(
            db,
            locked.owner_id,
            locked.epoch,
            # Nothing new is given before the PC has compared what it holds.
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
    session: user_daemon.SessionSnapshot,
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
    session: user_daemon.SessionSnapshot,
    held: ReconcileBody,
) -> ControlOutcome:
    decisions, missing = await task_launches.reconcile(
        db,
        locked.owner_id,
        locked.epoch,
        [(task.task_id, task.attempt_id, task.dispatch_gen) for task in held.held],
        held_ids=held.held_task_ids,
    )
    await user_daemon.mark_reconciled(db, locked.owner_id, locked.epoch, now=locked.now)
    body: dict[str, object] = {
        'decisions': [
            {
                'task_id': str(item.key.job_id),
                'attempt_id': str(item.key.attempt_id),
                'dispatch_gen': item.key.assignment_no,
                'start_request_id': item.start_request_id,
                'start_decision': item.start_decision,
                # No run can be cancelled yet.
                'cancel_requested': False,
                'accepted_result_seq': item.accepted_result_seq,
            }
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
    session: user_daemon.SessionSnapshot,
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
    """The output as an execution result, if it is one. What is wrong with it is not logged: it may hold secrets."""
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
    session: user_daemon.SessionSnapshot,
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
            observed_model=result.observed_model,
            applied_config_version=result.applied_config_version,
            output=_exec_output(result.output),
        ),
        now=locked.now,
    )
    if outcome != 'accepted':
        return _error_reply(envelope, outcome, session_id=session.session_id)
    return _ok_reply(envelope, _accepted(result), session_id=session.session_id)


def _named_key(named: tuple[str, str, int]) -> Key | None:
    task_id, attempt_id, dispatch_gen = named
    try:
        return execution_launches.Key(UUID(task_id), UUID(attempt_id), dispatch_gen)
    except ValueError:
        return None


def _artifact_reply(envelope: RawControlEnvelope, outcome: task_artifacts.Outcome, session_id: str) -> ControlOutcome:
    if outcome.error is not None:
        return _error_reply(envelope, outcome.error, session_id=session_id)
    assert outcome.body is not None
    return _ok_reply(envelope, outcome.body, session_id=session_id)


async def _handle_artifact_begin(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    begin: BeginBody,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    key = _named_key((begin.task_id, begin.attempt_id, begin.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    outcome = await task_artifacts.begin(
        db,
        locked.owner_id,
        locked.epoch,
        key,
        artifact_id=begin.artifact_id,
        upload_id=begin.upload_id,
        size_bytes=begin.size_bytes,
        uploads=uploads,
        now=locked.now,
    )
    return _artifact_reply(envelope, outcome, session.session_id)


async def _handle_artifact_chunk(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    chunk: ChunkBody,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    key = _named_key((chunk.task_id, chunk.attempt_id, chunk.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    outcome = await task_artifacts.chunk(
        db,
        locked.owner_id,
        locked.epoch,
        key,
        artifact_id=chunk.artifact_id,
        upload_id=chunk.upload_id,
        index=chunk.index,
        data=base64.b64decode(chunk.data_base64),
        uploads=uploads,
        now=locked.now,
    )
    return _artifact_reply(envelope, outcome, session.session_id)


async def _handle_artifact_status(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    key_body: ArtifactKey,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    key = _named_key((key_body.task_id, key_body.attempt_id, key_body.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    outcome = await task_artifacts.status(
        db, locked.owner_id, locked.epoch, key, artifact_id=key_body.artifact_id, uploads=uploads
    )
    return _artifact_reply(envelope, outcome, session.session_id)


async def _handle_artifact_fail(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    fail: FailBody,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    key = _named_key((fail.task_id, fail.attempt_id, fail.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    outcome = await task_artifacts.fail(
        db,
        locked.owner_id,
        locked.epoch,
        key,
        artifact_id=fail.artifact_id,
        reason=fail.reason,
        uploads=uploads,
        now=locked.now,
    )
    return _artifact_reply(envelope, outcome, session.session_id)


async def _handle_artifact_finish_precheck(
    db: AsyncSession,
    *,
    envelope: RawControlEnvelope,
    locked: LockedControlCredential,
    session: user_daemon.SessionSnapshot,
    finish: FinishBody,
    uploads: EvidenceUploads,
) -> ControlOutcome:
    key = _named_key((finish.task_id, finish.attempt_id, finish.dispatch_gen))
    if key is None:
        return _error_reply(envelope, 'stale_dispatch', session_id=session.session_id)
    precheck = await task_artifacts.finish_precheck(
        db,
        locked.owner_id,
        locked.epoch,
        key,
        artifact_id=finish.artifact_id,
        upload_id=finish.upload_id,
        uploads=uploads,
        now=locked.now,
    )
    if isinstance(precheck, task_artifacts.Outcome):
        return _artifact_reply(envelope, precheck, session.session_id)
    raise _FinishReadyError(precheck, envelope, session.session_id)


async def _finish_lookup(
    factory: SessionFactory,
    plan: task_artifacts.FinishPlan,
    file: task_artifacts.FileOutcome,
) -> task_artifacts.Outcome:
    try:
        async with factory() as db:
            async with db.begin():
                return await task_artifacts.finish_lookup(db, plan, file)
    except Exception:
        return task_artifacts.Outcome(error='unavailable')


async def _finish_after_precheck(
    factory: SessionFactory,
    ready: _FinishReadyError,
    *,
    token: object,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> ControlOutcome:
    plan = ready.plan
    envelope = ready.envelope
    now = user_daemon.now_utc()
    file = await task_artifacts.finish_file(plan, uploads=uploads, upload_client=upload_client, bucket=bucket, now=now)
    if isinstance(file, task_artifacts.Outcome):
        return _artifact_reply(envelope, file, ready.session_id)
    upload_key = (plan.key.job_id, plan.key.assignment_no, plan.artifact_id)
    outcome = await _register_finish(
        factory,
        ready,
        file=file,
        token=token,
        upload_client=upload_client,
        bucket=bucket,
    )
    await _finish_cleanup(
        outcome,
        upload_key=upload_key,
        object_key=file.object_key,
        plan=plan,
        uploads=uploads,
        upload_client=upload_client,
        bucket=bucket,
    )
    return _artifact_reply(envelope, outcome, ready.session_id)


async def _register_finish(
    factory: SessionFactory,
    ready: _FinishReadyError,
    *,
    file: task_artifacts.FileOutcome,
    token: object,
    upload_client: S3Client | None,
    bucket: str,
) -> task_artifacts.Outcome:
    plan, envelope = ready.plan, ready.envelope
    object_key = file.object_key
    object_deleted = False

    def undo() -> None:
        nonlocal object_deleted
        if object_key is not None and upload_client is not None:
            storage.delete_object(upload_client, bucket, object_key)
            object_deleted = True

    outcome: task_artifacts.Outcome
    try:
        async with factory() as db:
            async with session_transaction(db):
                await db.begin()
                if object_key is not None and upload_client is not None:
                    undo_if_rolled_back(db, undo)
                locked = await user_daemon.lock_control_credential(
                    db, token=token, device_id=envelope.device_id, device_epoch=envelope.device_epoch
                )
                if locked is None:
                    outcome = task_artifacts.Outcome(
                        error='auth_expired', delete_object=object_key is not None, cleanup_temp=True
                    )
                elif isinstance(locked, Refusal):
                    outcome = task_artifacts.Outcome(
                        error=locked.code, delete_object=object_key is not None, cleanup_temp=True
                    )
                else:
                    outcome = await task_artifacts.finish_register(
                        db, locked.owner_id, locked.epoch, plan, file, now=locked.now
                    )
    except Exception as exc:
        if is_refused_by_server(exc):
            outcome = task_artifacts.Outcome(error='unavailable')
        else:
            outcome = await _finish_lookup(factory, plan, file)
    if object_deleted and outcome.delete_object:
        outcome = replace(outcome, delete_object=False)
    return outcome


async def _finish_cleanup(
    outcome: task_artifacts.Outcome,
    *,
    upload_key: tuple[UUID, int, str],
    object_key: str | None,
    plan: task_artifacts.FinishPlan,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> None:
    if outcome.delete_object and object_key is not None and upload_client is not None:
        try:
            await asyncio.to_thread(storage.delete_object, upload_client, bucket, object_key)
        except Exception as exc:
            log.warning('Could not remove an unreferenced evidence object ({})', type(exc).__name__)
    if outcome.cleanup_temp:
        await asyncio.to_thread(uploads.discard, upload_key, round_no=plan.upload_round, upload_id=plan.upload_id)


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
