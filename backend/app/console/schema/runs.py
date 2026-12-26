"""One attempt as the round screens list it, and everything the run screen shows of it.

A field with a default is left out of the response until there is something to say; every other field is always sent.
"""

from typing import Literal
from uuid import UUID

from pydantic.json_schema import SkipJsonSchema

from backend.app.console.schema.accounts import EmailOutput
from backend.app.console.schema.timestamps import UtcOutput
from backend.common.schema import WireOutput

type RunStatus = Literal['waiting', 'running', 'recorded', 'aborted']
type VerdictCode = Literal['PASS', 'FAIL', 'BLOCKED', 'INCONCLUSIVE']
type RunAbortCause = Literal[
    'start_rejected',
    'not_permitted',
    'grant_lost',
    'config_mismatch',
    'spawn_failed',
    'login_required',
    'model_mismatch',
    'timeout',
    'output_invalid',
    'outcome_unknown',
    'worker_error',
    'human_stop',
    'waiting_cancelled',
    'device_replaced',
    'cleanup',
]
type TcWaitReason = Literal[
    'person_limit',
    'exclusive',
    'slot',
    'connection',
    'login',
    'cleanup',
    'not_ready',
    'isolation_not_ready',
    'isolation_unknown',
    'provider_not_installed',
    'role_unsupported',
    'model_unavailable',
    'effort_unsupported',
]
type ReviewWaitReason = Literal[
    'slot',
    'connection',
    'login',
    'not_ready',
    'isolation_not_ready',
    'isolation_unknown',
    'profile_required',
    'provider_disabled',
    'provider_not_installed',
    'role_unsupported',
    'model_unavailable',
    'effort_unsupported',
]
type StopPhase = Literal['requested', 'delivery_pending', 'terminating', 'evidence_pending', 'aborted']
type ReviewState = Literal['waiting', 'running', 'completed', 'failed', 'ended']
type ReviewConclusion = Literal['confirmed', 'insufficient_evidence', 'verdict_mismatch', 'missing_procedure']
type DaemonConnection = Literal[
    'none', 'connected', 'unconfirmed', 'offline', 'update_required', 'reconnect_required', 'disconnected'
]
type Provider = Literal['codex', 'claude']
type Effort = Literal['low', 'medium', 'high', 'xhigh']


class ProfileSnapshot(WireOutput):
    """The profile as requested when the run was accepted. The observed model is recorded separately."""

    profile_id: UUID
    kind: Literal['tc_default', 'review_default', 'custom']
    revision: int
    name: str
    provider: Provider
    requested_model: str
    # Only a review whose model's default effort nobody reported keeps none until it is first assigned.
    reasoning_effort: Effort | None


class RunProfiles(WireOutput):
    tc: ProfileSnapshot
    review: ProfileSnapshot | None


class StopView(WireOutput):
    run_id: UUID
    phase: StopPhase
    exit_unconfirmed: bool
    pending_evidence: int | None


class Attempt(WireOutput):
    run_id: UUID
    attempt_no: int
    status: RunStatus
    verdict: VerdictCode | None
    abort_cause: RunAbortCause | None
    requester_id: UUID
    requester_name: EmailOutput
    step_done: int
    step_total: int
    requested_at: UtcOutput
    started_at: UtcOutput | None
    version: int
    wait_reason: TcWaitReason | SkipJsonSchema[None] = None
    wait_device_name: str | SkipJsonSchema[None] = None
    wait_provider: Provider | SkipJsonSchema[None] = None
    stop: StopView | SkipJsonSchema[None] = None
    exit_unconfirmed: Literal[True] | SkipJsonSchema[None] = None
    review_state: ReviewState | SkipJsonSchema[None] = None
    latest_completed_review: ReviewConclusion | None = None


class Observation(WireOutput):
    launch_id: UUID
    provider: Provider
    cli_version: str | None
    applied_revision: int | None
    observed_model: str | None
    source: Literal['provider_event', 'unknown']


class Evidence(WireOutput):
    evidence_id: UUID
    name: str
    media_type: str
    registered_at: UtcOutput
    bytes: int
    sha256: str


class Step(WireOutput):
    step_id: str
    position: int
    title: str
    outcome: Literal['passed', 'failed', 'blocked', 'not_run'] | SkipJsonSchema[None] = None
    observation: str | SkipJsonSchema[None] = None
    reason: str | SkipJsonSchema[None] = None
    evidence_kinds: list[str] | SkipJsonSchema[None] = None
    criteria_version: int | SkipJsonSchema[None] = None
    quarantined_count: int | SkipJsonSchema[None] = None
    missing_count: int | SkipJsonSchema[None] = None
    evidence: list[Evidence]


class Assignment(WireOutput):
    """The PC the run was given to and the profile it was asked to use, as recorded then."""

    device_id: str
    generation: int
    assignment_no: int
    os: str
    arch: str
    profile_id: UUID
    revision: int
    provider: Provider
    requested_model: str
    reasoning_effort: Effort


class ReviewProfileUse(WireOutput):
    review_attempt_id: UUID
    owner_id: UUID
    profile: ProfileSnapshot | None
    launch_id: UUID | None
    observations: list[Observation]
    wait_reason: ReviewWaitReason | None
    end_reason: Literal['review_held', 'round_finalized', 'device_replaced'] | None


class Cleanup(WireOutput):
    run_id: UUID
    status: Literal['aborted']
    recorded_by: UUID
    recorded_at: UtcOutput
    reason: str | None
    preserved_count: int
    exit_confirmed_at: UtcOutput | None


class RunDetail(WireOutput):
    attempt: Attempt
    tc_revision: int
    profiles: RunProfiles
    review_profiles: list[ReviewProfileUse]
    steps: list[Step]
    observations: list[Observation]
    exit_unconfirmed: bool
    device_name: str | None
    launch_id: UUID | None
    daemon_connection: DaemonConnection
    last_seen_at: UtcOutput | None
    active_step_id: str | None
    cleanup_allowed: bool
    cleanup_denied_reason: str | None
    pending_evidence: int | None
    evidence_recovery: Literal['idle', 'in_progress', 'unknown']
    assignment: Assignment | SkipJsonSchema[None] = None
    abort_cause: RunAbortCause | SkipJsonSchema[None] = None
    abort_actor: EmailOutput | None = None
    abort_reason: str | None = None
    ended_at: UtcOutput | SkipJsonSchema[None] = None
    verdict_reason: str | SkipJsonSchema[None] = None
    cleanup: Cleanup | SkipJsonSchema[None] = None
