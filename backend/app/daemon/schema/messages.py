import re

from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import parse_qsl

import msgspec

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    ValidationError,
    model_validator,
)

from backend.app.daemon.domain.errors import InvalidMessageError

_TIME_PATTERN = r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'
_REDIRECT_URI_PATTERN = (
    r'^http://127\.0\.0\.1:([1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|'
    r'65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])/callback$'
)


def _contract_time(value: object) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(_TIME_PATTERN, value):
        raise ValueError('A contract time with millisecond precision is required')
    return datetime.fromisoformat(value.removesuffix('Z') + '+00:00')


ContractTime = Annotated[
    datetime,
    BeforeValidator(_contract_time, json_schema_input_type=str),
    Field(json_schema_extra={'format': 'date-time', 'pattern': _TIME_PATTERN}),
]


def _no_nul(value: str) -> str:
    if '\x00' in value:
        raise ValueError('NUL characters are not allowed')
    return value


Token = Annotated[str, StringConstraints(min_length=1, max_length=256), AfterValidator(_no_nul)]
DeviceName = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'\S'), AfterValidator(_no_nul)]
HostString = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'\S'), AfterValidator(_no_nul)]
Reason = Annotated[str, StringConstraints(min_length=1, max_length=128)]
RedirectUri = Annotated[str, StringConstraints(pattern=_REDIRECT_URI_PATTERN)]
CodeVerifier = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9._~-]{43,128}$')]
CodeChallenge = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9_-]{43}$')]
OutputTime = Annotated[str, Field(json_schema_extra={'format': 'date-time', 'pattern': _TIME_PATTERN})]


class DaemonMessage(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Isolation(DaemonMessage):
    mode: Literal['process']
    ready: StrictBool
    reason: Reason | None

    @model_validator(mode='after')
    def validate_reason(self) -> Isolation:
        if self.ready and self.reason is not None:
            raise ValueError('A ready isolation check has no reason')
        if not self.ready and self.reason is None:
            raise ValueError('An unready isolation check needs a reason')
        return self


class KnownRegistration(DaemonMessage):
    controller_id: Token
    account_ref: Token
    device_epoch: Annotated[int, Field(ge=1, le=9007199254740991)]


class PrepareRequest(DaemonMessage):
    intent: Literal['register', 'replace', 'resume']
    login_method: Literal['browser', 'device_code']
    device_id: Token
    device_name: DeviceName
    os: HostString
    arch: HostString
    observed_at: ContractTime
    isolation: Isolation
    known_registration: KnownRegistration | None = None
    previous_request_id: Token | None = None

    @model_validator(mode='before')
    @classmethod
    def reject_null_resume_fields(cls, data: object) -> object:
        if isinstance(data, dict):
            for field in ('known_registration', 'previous_request_id'):
                if field in data and data[field] is None:
                    raise ValueError('Resume fields cannot be null')
        return data

    @model_validator(mode='after')
    def validate_resume_fields(self) -> PrepareRequest:
        resume_fields = (self.known_registration is not None) + (self.previous_request_id is not None)
        if self.intent == 'resume':
            if resume_fields != 1:
                raise ValueError('A resume request needs exactly one resume reference')
        elif resume_fields:
            raise ValueError('Only a resume request carries a resume reference')
        return self


class AuthorizeForm(DaemonMessage):
    registration_request_id: Token
    response_type: Literal['code']
    client_id: Literal['agent-daemon']
    redirect_uri: RedirectUri
    response_mode: Literal['form_post']
    state: Token
    code_challenge: CodeChallenge
    code_challenge_method: Literal['S256']


class AuthorizationCodeTokenForm(DaemonMessage):
    grant_type: Literal['authorization_code']
    client_id: Literal['agent-daemon']
    code: Token
    redirect_uri: RedirectUri
    code_verifier: CodeVerifier


class PrepareResponse(DaemonMessage):
    controller_id: Token
    registration_request_id: Token
    expires_at: OutputTime
    check_expires_at: OutputTime


class TokenResponse(DaemonMessage):
    controller_id: Token
    account_ref: Token
    device_id: Token
    device_epoch: Annotated[int, Field(ge=1, le=9007199254740991)]
    access_token: Token = Field(repr=False)
    token_type: Literal['Bearer'] = 'Bearer'
    expires_at: OutputTime


def parse_prepare(raw: bytes) -> PrepareRequest:
    try:
        return PrepareRequest.model_validate(msgspec.json.decode(raw))
    except msgspec.DecodeError, ValidationError, TypeError, ValueError:
        raise InvalidMessageError from None


def parse_form(raw: bytes, content_type: str) -> dict[str, str]:
    media_type = content_type.partition(';')[0].strip().lower()
    if media_type != 'application/x-www-form-urlencoded':
        raise ValueError('Only URL-encoded forms are accepted')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('The form body must be UTF-8') from exc
    pairs = parse_qsl(text, keep_blank_values=True, strict_parsing=True)
    values: dict[str, str] = {}
    for key, value in pairs:
        if key in values:
            raise ValueError('Duplicate form fields are not allowed')
        values[key] = value
    return values


def parse_authorize(raw: bytes, content_type: str) -> AuthorizeForm:
    try:
        return AuthorizeForm.model_validate(parse_form(raw, content_type))
    except ValidationError, TypeError, ValueError:
        raise InvalidMessageError from None


def parse_authorization_code_token(raw: bytes, content_type: str) -> AuthorizationCodeTokenForm:
    try:
        values = parse_form(raw, content_type)
        if values.get('grant_type') != 'authorization_code':
            raise ValueError('Only the authorization code grant is supported')
        return AuthorizationCodeTokenForm.model_validate(values)
    except ValidationError, TypeError, ValueError:
        raise InvalidMessageError from None


__all__ = [
    'AuthorizationCodeTokenForm',
    'AuthorizeForm',
    'DaemonMessage',
    'PrepareRequest',
    'PrepareResponse',
    'TokenResponse',
    'parse_authorization_code_token',
    'parse_authorize',
    'parse_form',
    'parse_prepare',
]
