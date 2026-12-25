from pydantic import BaseModel, ConfigDict, Field

_CODE_PATTERN = r'^[a-z][a-z0-9_]{0,63}$'


class PlainErrorDetail(BaseModel):
    model_config = ConfigDict(extra='forbid')

    code: str = Field(pattern=_CODE_PATTERN)
    retryable: bool


class PlainError(BaseModel):
    """Error of a PC control request that is not answered with an OAuth error or a control envelope."""

    model_config = ConfigDict(extra='forbid')

    error: PlainErrorDetail


class OAuthError(BaseModel):
    """Refusal of a device code or token request."""

    model_config = ConfigDict(extra='forbid')

    error: str = Field(pattern=_CODE_PATTERN)
