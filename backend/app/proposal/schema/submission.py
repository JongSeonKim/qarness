from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, model_validator

from backend.common.exception.contract_failure import ContractFailureError


class Submission(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: UUID
    entity: Literal['tc', 'tool']
    operation: Literal['create', 'update']
    target_id: UUID | None = None
    base_revision: Annotated[StrictInt, Field(ge=1)] | None = None
    replacement: dict[str, object] = Field(min_length=1, repr=False)
    reason: str

    @model_validator(mode='after')
    def validate_submission(self) -> Submission:
        if not self.reason.strip() or '\x00' in self.reason:
            raise ValueError('A reason without NUL is required')
        if self.operation == 'update':
            if self.target_id is None or self.base_revision is None:
                raise ValueError('A target and base revision are required for updates')
        elif self.model_fields_set & {'target_id', 'base_revision'}:
            raise ValueError('A create request has no target or base revision')
        return self


def parse(payload: dict[str, object]) -> Submission:
    try:
        return Submission.model_validate(payload)
    except ValidationError:
        raise ContractFailureError('INVALID_PAYLOAD') from None
