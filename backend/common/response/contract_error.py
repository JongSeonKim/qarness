from pydantic import BaseModel, Field


class ContractError(BaseModel):
    """Stable error shared by the E01 and E05 HTTP contracts."""

    code: str = Field(pattern=r'^[A-Z][A-Z0-9_]{0,63}$')
    reason: str = Field(min_length=1, max_length=256)
    retryable: bool
