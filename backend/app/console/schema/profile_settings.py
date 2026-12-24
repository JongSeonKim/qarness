from typing import Annotated
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import AfterValidator, Field, StrictBool, StrictInt, StringConstraints, model_validator

from backend.app.console.schema import WireModel, WireOutput
from backend.app.console.schema.environment import (
    ProfileEffort,  # ruff:ignore[typing-only-first-party-import]
    ProfileRole,  # ruff:ignore[typing-only-first-party-import]
    ProviderName,  # ruff:ignore[typing-only-first-party-import]
)


def _storable(value: str) -> str:
    if '\x00' in value:
        raise ValueError('NUL is not allowed')
    value.encode()  # An unpaired surrogate cannot be stored.
    return value


DeviceId = Annotated[str, StringConstraints(min_length=1, max_length=256)]
Generation = Annotated[StrictInt, Field(ge=1)]
ExpectedRevision = Annotated[StrictInt, Field(ge=0)]
ProfileName = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'\S'), AfterValidator(_storable)]
Memo = Annotated[str, StringConstraints(max_length=500), AfterValidator(_storable)]
Model = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')]


class BuiltinSettings(WireModel):
    """The whole editable value of a built-in profile. A null effort means the model's own default."""

    provider: ProviderName
    model: Model
    reasoning_effort: ProfileEffort | None


class ProfileInput(BuiltinSettings):
    name: ProfileName
    memo: Memo = Field(repr=False)


class CurrentPc(WireModel):
    """The PC whose reported candidates the screen showed."""

    device_id: DeviceId
    generation: Generation


class CreateProfile(CurrentPc):
    value: ProfileInput


class UpdateProfile(CurrentPc):
    expected_revision: ExpectedRevision
    value: ProfileInput | BuiltinSettings

    @model_validator(mode='after')
    def validate_first_write(self) -> UpdateProfile:
        # Only a built-in profile exists without a saved value.
        if self.expected_revision == 0 and isinstance(self.value, ProfileInput):
            raise ValueError('The first save of a built-in profile takes its settings only')
        return self


class ArchiveProfile(CurrentPc):
    expected_revision: ExpectedRevision


class ProviderChange(CurrentPc):
    expected_revision: ExpectedRevision
    enabled: StrictBool
    # The default roles the person saw when confirming to switch off; left out, it means none.
    acknowledged_defaults: list[ProfileRole] = Field(default_factory=list, max_length=2)

    @model_validator(mode='after')
    def validate_acknowledgement(self) -> ProviderChange:
        if self.enabled and 'acknowledged_defaults' in self.model_fields_set:
            raise ValueError('Only switching a provider off is confirmed')
        if len(set(self.acknowledged_defaults)) != len(self.acknowledged_defaults):
            raise ValueError('Acknowledged roles must be unique')
        return self


class ProfileSaved(WireOutput):
    profile_id: UUID
    revision: Annotated[int, Field(ge=1)]
