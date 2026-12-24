from typing import Annotated, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import Field, StrictBool, StringConstraints, model_validator

from backend.app.console.schema import WireModel, WireOutput
from backend.app.console.schema.timestamps import UtcOutput  # ruff:ignore[typing-only-first-party-import]
from backend.common.daemon_contract import CALLBACK_URI_PATTERN, USER_CODE_PATTERN

Name = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'\S')]
HostValue = Annotated[str, StringConstraints(pattern=r'\S')]
DeviceId = Annotated[str, StringConstraints(min_length=1, max_length=256)]
ActionUri = Annotated[str, StringConstraints(pattern=CALLBACK_URI_PATTERN)]
Count = Annotated[int, Field(ge=0)]


class Approval(WireModel):
    expected_generation: Count
    # True when the screen approved without asking the person.
    automatic: StrictBool = Field(default_factory=bool)


class DeviceCode(WireModel):
    user_code: Annotated[str, StringConstraints(pattern=USER_CODE_PATTERN)]


class PairingRef(WireOutput):
    pairing_id: UUID


class PreviousDevice(WireOutput):
    device_id: DeviceId
    name: Name
    os: HostValue
    arch: HostValue
    connection: Literal['connected', 'unconfirmed', 'offline', 'update_required', 'reconnect_required', 'disconnected']


class ApprovalPrompt(WireOutput):
    phase: Literal['awaiting_approval'] = 'awaiting_approval'
    auto_approve: bool
    kind: Literal['initial', 'replacement', 'resume']
    name: Name
    os: HostValue
    arch: HostValue
    checked_at: UtcOutput
    created_at: UtcOutput
    expires_at: UtcOutput
    generation: Count
    previous_device: PreviousDevice | None
    replaces: Literal['other_device', 'same_device', 'disconnected'] | None
    running: Count
    waiting: Count
    reviewing: Count
    waiting_review: Count


class ApprovalConflict(WireOutput):
    phase: Literal['registration_conflict'] = 'registration_conflict'
    name: Name
    os: HostValue
    arch: HostValue
    expires_at: UtcOutput
    current_device: PreviousDevice


class ApprovalUnavailable(WireOutput):
    phase: Literal['resume_unavailable'] = 'resume_unavailable'
    reason: Literal['not_registered', 'revoked']
    name: Name
    expires_at: UtcOutput


class ApprovalProgress(WireOutput):
    phase: Literal[
        'approved', 'connecting', 'activated', 'reconnect_required', 'update_required', 'disconnected', 'failed'
    ]
    kind: Literal['initial', 'replacement', 'resume']
    name: Name
    replaces: Literal['other_device', 'same_device', 'disconnected'] | None
    previous_name: Name | None
    expires_at: UtcOutput | None
    generation: Annotated[int, Field(ge=1)] | None
    reason: Literal['expired', 'changed'] | None


class ApprovalCancelled(WireOutput):
    phase: Literal['cancelled'] = 'cancelled'
    name: Name


type ApprovalView = Annotated[
    ApprovalPrompt | ApprovalConflict | ApprovalUnavailable | ApprovalProgress | ApprovalCancelled,
    Field(discriminator='phase'),
]


class ApprovedCallbackFields(WireOutput):
    state: Annotated[str, StringConstraints(min_length=1)]
    code: Annotated[str, StringConstraints(min_length=1)]


class CancelledCallbackFields(WireOutput):
    state: Annotated[str, StringConstraints(min_length=1)]
    error: Literal['access_denied'] = 'access_denied'


type CallbackFields = ApprovedCallbackFields | CancelledCallbackFields


class ApprovalCallback(WireOutput):
    action: ActionUri
    fields: CallbackFields


class ApprovalResult(WireOutput):
    phase: Literal['approved', 'cancelled']
    callback: ApprovalCallback | None

    @model_validator(mode='after')
    def validate_callback_fields(self) -> ApprovalResult:
        if self.callback is None:
            return self
        if self.phase == 'approved' and not isinstance(self.callback.fields, ApprovedCallbackFields):
            raise ValueError('An approved pairing callback carries a code')
        if self.phase == 'cancelled' and not isinstance(self.callback.fields, CancelledCallbackFields):
            raise ValueError('A cancelled pairing callback carries access_denied')
        return self
