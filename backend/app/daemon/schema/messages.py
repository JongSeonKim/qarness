import re

from datetime import datetime
from typing import Annotated, Any, Literal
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


def has_invalid_string(value: str) -> bool:
    return '\x00' in value or any(0xD800 <= ord(character) <= 0xDFFF for character in value)


def reject_invalid_strings(value: object) -> None:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if has_invalid_string(item):
                raise ValueError('Strings cannot contain NUL or unpaired surrogates')
        elif isinstance(item, dict):
            for key, nested in item.items():
                if isinstance(key, str) and has_invalid_string(key):
                    raise ValueError('Strings cannot contain NUL or unpaired surrogates')
                stack.append(nested)
        elif isinstance(item, (list, tuple)):
            stack.extend(item)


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
    def validate_strings(cls, data: object) -> object:
        reject_invalid_strings(data)
        return data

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


class DeviceCodeTokenForm(DaemonMessage):
    grant_type: Literal['urn:ietf:params:oauth:grant-type:device_code']
    client_id: Literal['agent-daemon']
    device_code: Token


class DeviceForm(DaemonMessage):
    client_id: Literal['agent-daemon']
    registration_request_id: Token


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


class DeviceResponse(DaemonMessage):
    device_code: Token = Field(repr=False)
    user_code: Annotated[str, StringConstraints(pattern=r'^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$')]
    verification_uri: Annotated[str, StringConstraints(pattern=r'^https?://[^?#]+$')]
    expires_in: Annotated[int, Field(ge=1)]
    interval: Annotated[int, Field(ge=1)]


def parse_prepare(raw: bytes) -> PrepareRequest:
    try:
        decoded: Any = msgspec.json.decode(raw)
        reject_invalid_strings(decoded)
        return PrepareRequest.model_validate(decoded)
    except msgspec.DecodeError, ValidationError, TypeError, ValueError, RecursionError:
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


def parse_device(raw: bytes, content_type: str) -> DeviceForm:
    try:
        return DeviceForm.model_validate(parse_form(raw, content_type))
    except ValidationError, TypeError, ValueError:
        raise InvalidMessageError from None


type TokenForm = AuthorizationCodeTokenForm | DeviceCodeTokenForm


def parse_token(raw: bytes, content_type: str) -> TokenForm:
    try:
        values = parse_form(raw, content_type)
        grant_type = values.get('grant_type')
        if grant_type == 'authorization_code':
            return AuthorizationCodeTokenForm.model_validate(values)
        if grant_type == 'urn:ietf:params:oauth:grant-type:device_code':
            return DeviceCodeTokenForm.model_validate(values)
        raise ValueError('The token grant is not supported')
    except ValidationError, TypeError, ValueError:
        raise InvalidMessageError from None


__all__ = [
    'AuthorizationCodeTokenForm',
    'AuthorizeForm',
    'DaemonMessage',
    'DeviceCodeTokenForm',
    'DeviceForm',
    'DeviceResponse',
    'PrepareRequest',
    'PrepareResponse',
    'TokenForm',
    'TokenResponse',
    'has_invalid_string',
    'parse_authorize',
    'parse_device',
    'parse_form',
    'parse_prepare',
    'parse_token',
    'reject_invalid_strings',
]
