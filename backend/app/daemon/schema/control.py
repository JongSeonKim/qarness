"""PC control request envelopes and operation bodies."""

import base64
import binascii
import json

from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from backend.app.daemon.domain.errors import InvalidMessageError
from backend.app.daemon.schema.messages import (
    ContractTime,
    Isolation,
    Reason,
    Token,
    has_invalid_string,
    reject_invalid_strings,
)

_PROTOCOL_VERSION = 1
_ALLOWED_ENVELOPE_FIELDS = frozenset({
    'protocol_version',
    'op',
    'request_id',
    'device_id',
    'device_epoch',
    'session_id',
    'body',
})
_CAPABILITY_PATTERN = r'^[a-z][a-z0-9_]{0,63}$'
_FINGERPRINT_PATTERN = r'^[0-9a-f]{64}$'

Counter = Annotated[int, Field(ge=1, le=9007199254740991)]
Bytes = Annotated[int, Field(ge=0)]
Capability = Annotated[str, StringConstraints(pattern=_CAPABILITY_PATTERN)]
Effort = Annotated[str, StringConstraints(min_length=1)]
ModelId = Annotated[str, StringConstraints(min_length=1, max_length=128)]
DaemonVersion = Annotated[str, StringConstraints(min_length=1, max_length=80)]
Fingerprint = Annotated[str, StringConstraints(pattern=_FINGERPRINT_PATTERN)]
Stage = Literal['prepare', 'execute', 'review', 'stop', 'report']
Producer = Literal['daemon', 'claude_code', 'codex', 'agy']
Role = Literal['exec', 'review']
Provider = Literal['claude_code', 'codex', 'agy']
DaemonState = Literal[
    'waiting',
    'start_pending',
    'starting',
    'running',
    'stopping',
    'rejected',
    'canceled',
    'expired',
    'failed',
    'timed_out',
    'succeeded',
    'start_unknown',
    'outcome_unknown',
]


class ControlMessage(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    @model_validator(mode='before')
    @classmethod
    def validate_strings(cls, data: object) -> object:
        reject_invalid_strings(data)
        return data


class EnvelopeParseError(Exception):
    """A control frame does not contain a readable request envelope."""


@dataclass(frozen=True, slots=True)
class RawControlEnvelope:
    raw: dict[str, Any]
    duplicate_keys: bool
    protocol_version: object
    op: str
    request_id: str
    device_id: str
    device_epoch: int


@dataclass(frozen=True, slots=True)
class ParsedControlRequest:
    op: str
    request_id: str
    session_id: str | None
    body: ControlMessage


class ModelReport(ControlMessage):
    id: ModelId
    roles: list[Role]
    efforts: list[Effort]
    default_effort: Effort | None = None

    @model_validator(mode='after')
    def validate_unique_items(self) -> ModelReport:
        if len(set(self.roles)) != len(self.roles):
            raise ValueError('Model roles must be unique')
        if len(set(self.efforts)) != len(self.efforts):
            raise ValueError('Model efforts must be unique')
        return self


class RoleReady(ControlMessage):
    role: Role
    ready: StrictBool
    reason: Reason | None

    @model_validator(mode='after')
    def validate_reason(self) -> RoleReady:
        if self.ready and self.reason is not None:
            raise ValueError('A ready role has no reason')
        if not self.ready and self.reason is None:
            raise ValueError('An unready role needs a reason')
        return self


class ProviderReport(ControlMessage):
    provider: Provider
    installed: StrictBool
    version: str | None = Field(max_length=80, min_length=1)
    login: Literal['authenticated', 'expired', 'signed_out', 'unknown']
    observed_at: ContractTime
    reason: Reason | None
    models: Annotated[list[ModelReport], Field(max_length=100)]
    roles: Annotated[list[RoleReady], Field(max_length=2)]

    @model_validator(mode='after')
    def validate_consistency(self) -> ProviderReport:
        if not self.installed and (self.version is not None or self.models):
            raise ValueError('An uninstalled provider has neither version nor models')
        if self.installed and self.login == 'unknown' and self.reason != 'login_unknown':
            raise ValueError('An unknown login needs login_unknown reason')
        return self


class HelloBody(ControlMessage):
    daemon_version: DaemonVersion
    capabilities: list[Capability]
    isolation: Isolation
    providers: Annotated[list[ProviderReport], Field(max_length=3)]
    observed_at: ContractTime

    @model_validator(mode='after')
    def validate_unique_capabilities(self) -> HelloBody:
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError('Capabilities must be unique')
        return self


class Usage(ControlMessage):
    used: Bytes
    limit: Bytes


class ProviderUsage(ControlMessage):
    provider: Provider
    used: Bytes
    limit: Bytes


class Capacity(ControlMessage):
    pc: Usage
    providers: Annotated[list[ProviderUsage], Field(max_length=3)]


class HeartbeatBody(ControlMessage):
    heartbeat_seq: Counter
    observed_at: ContractTime
    isolation: Isolation
    isolation_observed_at: ContractTime
    providers: Annotated[list[ProviderReport], Field(max_length=3)]
    capacity: Capacity


class HeldTask(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    state: DaemonState
    seq: Counter
    spec_fingerprint: Fingerprint


class TerminationUpdate(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    result_seq: Counter
    termination: Literal['confirmed']
    observed_at: ContractTime


class ClaimBody(ControlMessage):
    limit: Annotated[int, Field(ge=0, le=1)]
    held_task_ids: list[Token]
    held: list[HeldTask]

    @model_validator(mode='after')
    def validate_unique_items(self) -> ClaimBody:
        if len(set(self.held_task_ids)) != len(self.held_task_ids):
            raise ValueError('Held task IDs must be unique')
        return self


class StartBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    spec_fingerprint: Fingerprint


class TaskKey(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter


class ReconcileBody(ControlMessage):
    held_task_ids: list[Token]
    held: list[HeldTask]
    termination_updates: Annotated[list[TerminationUpdate], Field(min_length=1)] | None = None

    @model_validator(mode='after')
    def validate_unique_items(self) -> ReconcileBody:
        if len(set(self.held_task_ids)) != len(self.held_task_ids):
            raise ValueError('Held task IDs must be unique')
        return self

    @model_validator(mode='before')
    @classmethod
    def reject_null_termination_updates(cls, data: object) -> object:
        if isinstance(data, dict) and 'termination_updates' in data and data['termination_updates'] is None:
            raise ValueError('Termination updates cannot be null')
        return data


class ProgressBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    seq: Counter
    state: Literal['waiting', 'start_pending', 'starting', 'running', 'stopping']
    stage: Stage
    producer: Producer
    observed_at: ContractTime
    started_at: ContractTime | None = None
    reason: Reason | None = None
    wait_reason: Literal['pc_full', 'provider_full'] | None = None
    used: Bytes | None = None
    limit: Bytes | None = None
    applied_config_version: Token | None = None

    @model_validator(mode='after')
    def validate_running(self) -> ProgressBody:
        if self.state == 'running' and (self.started_at is None or self.applied_config_version is None):
            raise ValueError('A running report needs started_at and applied_config_version')
        return self


class EvidenceAccess(ControlMessage):
    evidence_ref: Token
    status: Literal['read', 'unconfirmed']
    source: Literal['provider_event', 'tool_result'] | None

    @model_validator(mode='after')
    def validate_source(self) -> EvidenceAccess:
        if self.status == 'read' and self.source is None:
            raise ValueError('A read evidence access needs a source')
        if self.status == 'unconfirmed' and self.source is not None:
            raise ValueError('An unconfirmed evidence access has no source')
        return self

    @model_validator(mode='before')
    @classmethod
    def reject_null_source(cls, data: object) -> object:
        if isinstance(data, dict) and data.get('status') == 'unconfirmed' and 'source' not in data:
            raise ValueError('Evidence access source is required')
        return data


class ResultBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    seq: Counter
    state: Literal[
        'rejected',
        'canceled',
        'expired',
        'failed',
        'timed_out',
        'succeeded',
        'start_unknown',
        'outcome_unknown',
    ]
    stage: Stage
    producer: Producer
    observed_at: ContractTime
    role: Role
    started_at: ContractTime | None
    termination: Literal['not_started', 'confirmed', 'unconfirmed']
    reason: Reason | None
    requested_model: ModelId
    observed_model: ModelId | None
    model_source: Literal['provider_event', 'unconfirmed']
    applied_config_version: Token | None
    output: dict[str, Any]
    evidence_access: list[EvidenceAccess] | None = None

    @model_validator(mode='after')
    def validate_consistency(self) -> ResultBody:
        if self.termination == 'not_started' and (
            self.state not in ('rejected', 'canceled', 'expired', 'failed')
            or self.started_at is not None
            or self.applied_config_version is not None
            or self.observed_model is not None
            or self.model_source != 'unconfirmed'
        ):
            raise ValueError('A not_started result must not report startup details')
        if self.state in ('rejected', 'expired') and (self.termination != 'not_started' or self.reason is None):
            raise ValueError('A rejected or expired result must be not_started with a reason')
        if self.state in ('start_unknown', 'outcome_unknown') and self.termination != 'unconfirmed':
            raise ValueError('An unknown result must be unconfirmed')
        if self.state == 'succeeded' and (
            self.termination != 'confirmed'
            or self.reason is not None
            or self.applied_config_version is None
            or self.started_at is None
        ):
            raise ValueError('A succeeded result needs confirmed startup details')
        if self.model_source == 'unconfirmed' and self.observed_model is not None:
            raise ValueError('An unconfirmed model source has no observed model')
        if self.model_source != 'unconfirmed' and self.observed_model is None:
            raise ValueError('An observed model source needs an observed model')
        if self.role == 'exec' and 'evidence_access' in self.model_fields_set:
            raise ValueError('An exec result does not carry evidence_access')
        return self


NonBlank = Annotated[str, StringConstraints(pattern=r'\S')]


class ExecStep(ControlMessage):
    step_id: Token
    status: Literal['passed', 'failed', 'blocked', 'not_run']
    observed: str
    evidence_kinds: list[str]
    artifact_ids: list[Token]

    @model_validator(mode='after')
    def validate_unique_items(self) -> ExecStep:
        if len(set(self.evidence_kinds)) != len(self.evidence_kinds):
            raise ValueError('Evidence kinds must be unique')
        if len(set(self.artifact_ids)) != len(self.artifact_ids):
            raise ValueError('Artifact IDs must be unique')
        return self


class ExecOutput(ControlMessage):
    """The ``output`` of an execution result. A result is received even when its output is not this."""

    format: Literal['qarness.exec-result/1']
    verdict: Literal['PASS', 'FAIL', 'BLOCKED', 'INCONCLUSIVE']
    # Shown as the reason of the verdict, so it has to say something.
    summary: NonBlank
    steps: Annotated[list[ExecStep], Field(min_length=1)]
    evidence_issues: list[Annotated[str, StringConstraints(min_length=1)]] | None = None

    @model_validator(mode='before')
    @classmethod
    def reject_null_issues(cls, data: object) -> object:
        if isinstance(data, dict) and 'evidence_issues' in data and data['evidence_issues'] is None:
            raise ValueError('evidence_issues cannot be null')
        return data


class ArtifactKey(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    artifact_id: Token


class BeginBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    artifact_id: Token
    upload_id: Token
    size_bytes: Annotated[int, Field(ge=0, le=10485760)]


class ChunkBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    artifact_id: Token
    upload_id: Token
    index: Bytes
    data_base64: Annotated[str, Field(max_length=174764)]

    @field_validator('data_base64')
    @classmethod
    def validate_base64(cls, value: str) -> str:
        try:
            base64.b64decode(value.encode('ascii'), validate=True)
        except binascii.Error, ValueError, UnicodeEncodeError:
            raise ValueError('data_base64 must be valid base64') from None
        return value


class FinishBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    artifact_id: Token
    upload_id: Token


class FailBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    artifact_id: Token
    upload_id: Token | None = None
    reason: Reason

    @model_validator(mode='before')
    @classmethod
    def reject_null_upload(cls, data: object) -> object:
        if isinstance(data, dict) and 'upload_id' in data and data['upload_id'] is None:
            raise ValueError('upload_id cannot be null')
        return data


class ReadBody(ControlMessage):
    task_id: Token
    attempt_id: Token
    dispatch_gen: Counter
    source_attempt: TaskKey
    evidence_ref: Token
    index: Bytes


_BODY_MODELS: dict[str, type[ControlMessage]] = {
    'session.hello': HelloBody,
    'session.heartbeat': HeartbeatBody,
    'tasks.claim': ClaimBody,
    'tasks.start': StartBody,
    'tasks.reconcile': ReconcileBody,
    'tasks.cancel': TaskKey,
    'tasks.progress': ProgressBody,
    'tasks.result': ResultBody,
    'artifacts.begin': BeginBody,
    'artifacts.chunk': ChunkBody,
    'artifacts.finish': FinishBody,
    'artifacts.status': ArtifactKey,
    'artifacts.fail': FailBody,
    'artifacts.read': ReadBody,
}


def _decode_json_object(raw: bytes) -> tuple[dict[str, Any], bool]:
    duplicate_keys = False

    def pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal duplicate_keys
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                duplicate_keys = True
            result[key] = value
        return result

    def reject_constant(_value: str) -> Any:
        raise ValueError('JSON constants are not allowed')

    try:
        text = raw.decode('utf-8')
        value = json.loads(text, object_pairs_hook=pairs_hook, parse_constant=reject_constant)
    except UnicodeDecodeError, ValueError, TypeError, RecursionError:
        raise EnvelopeParseError from None
    if not isinstance(value, dict):
        raise EnvelopeParseError
    return value, duplicate_keys


def is_token(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 256 and not has_invalid_string(value)


def protocol_version_supported(value: object) -> bool:
    """Accept JSON number 1 (including 1.0), but never booleans or other values."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == _PROTOCOL_VERSION


def parse_control_envelope(raw: bytes) -> RawControlEnvelope:
    data, duplicate_keys = _decode_json_object(raw)
    op = data.get('op')
    request_id = data.get('request_id')
    device_id = data.get('device_id')
    device_epoch = data.get('device_epoch')
    if (
        not is_token(op)
        or not is_token(request_id)
        or not is_token(device_id)
        or not isinstance(device_epoch, int)
        or isinstance(device_epoch, bool)
        or not 1 <= device_epoch <= 9007199254740991
    ):
        raise EnvelopeParseError
    assert isinstance(op, str)
    assert isinstance(request_id, str)
    assert isinstance(device_id, str)
    return RawControlEnvelope(
        raw=data,
        duplicate_keys=duplicate_keys,
        protocol_version=data.get('protocol_version'),
        op=op,
        request_id=request_id,
        device_id=device_id,
        device_epoch=device_epoch,
    )


def validate_control_request(envelope: RawControlEnvelope) -> ParsedControlRequest:
    try:
        if envelope.duplicate_keys or set(envelope.raw) - _ALLOWED_ENVELOPE_FIELDS:
            raise ValueError('The request envelope has duplicate or unexpected fields')
        if not protocol_version_supported(envelope.protocol_version):
            raise ValueError('Unsupported protocol version')
        if envelope.op not in _BODY_MODELS:
            raise ValueError('Unknown operation')
        body_raw = envelope.raw.get('body')
        if not isinstance(body_raw, dict):
            raise TypeError('The body must be a JSON object')
        if envelope.op == 'session.hello':
            if 'session_id' in envelope.raw:
                raise ValueError('session.hello does not take a session_id')
            session_id = None
        else:
            session_id = envelope.raw.get('session_id')
            if not is_token(session_id):
                raise ValueError('The request needs a session_id')
        body = _BODY_MODELS[envelope.op].model_validate(body_raw)
    except ValidationError, ValueError, TypeError, RecursionError:
        raise InvalidMessageError from None
    return ParsedControlRequest(
        op=envelope.op,
        request_id=envelope.request_id,
        session_id=session_id,
        body=body,
    )


def control_body_hash(body: object) -> bytes:
    canonical = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return sha256(canonical).digest()


__all__ = [
    'ArtifactKey',
    'BeginBody',
    'ChunkBody',
    'ClaimBody',
    'ControlMessage',
    'EnvelopeParseError',
    'ExecOutput',
    'FailBody',
    'FinishBody',
    'HeartbeatBody',
    'HelloBody',
    'ParsedControlRequest',
    'ProgressBody',
    'RawControlEnvelope',
    'ReadBody',
    'ReconcileBody',
    'ResultBody',
    'StartBody',
    'TaskKey',
    'control_body_hash',
    'is_token',
    'parse_control_envelope',
    'protocol_version_supported',
    'validate_control_request',
]
