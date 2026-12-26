from pydantic import BaseModel, Field, model_validator


class ContractError(BaseModel):
    """Stable error shared by the E01 and E05 HTTP contracts."""

    code: str = Field(pattern=r'^[A-Z][A-Z0-9_]{0,63}$')
    reason: str = Field(min_length=1, max_length=256)
    retryable: bool

    @model_validator(mode='after')
    def validate_conflict(self) -> ContractError:
        if self.retryable and self.code in {
            'ALREADY_DECIDED',
            'PROPOSAL_PENDING',
            'STALE_REVISION',
            'REQUEST_CHANGED',
            'TOOL_NAME_TAKEN',
            'CATEGORY_NAME_TAKEN',
            'CATEGORY_DELETED',
            'ADMIN_REQUIRED',
        }:
            raise ValueError('This conflict requires a new decision')
        return self
