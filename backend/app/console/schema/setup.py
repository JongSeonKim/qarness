"""첫 관리자 설정의 입력과 공통 오류 응답."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from backend.app.system.domain.installation import SETUP_SECRET_PATTERN, decode_setup_secret, setup_digest
from backend.app.user.domain.credentials import MIN_PASSWORD_LENGTH, meets_password_rules, normalize_email


class Setup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)

    setup_secret: Annotated[SecretStr, Field(alias='setupSecret', json_schema_extra={'pattern': SETUP_SECRET_PATTERN})]
    email: Annotated[str, Field(json_schema_extra={'format': 'email'})]
    password: Annotated[
        SecretStr,
        Field(
            min_length=MIN_PASSWORD_LENGTH,
            description='유효한 UTF-8 텍스트. ASCII 대문자, 숫자, 문장부호를 각각 하나 이상 포함합니다.',
        ),
    ]

    @field_validator('setup_secret')
    @classmethod
    def canonical_secret(cls, value: SecretStr) -> SecretStr:
        decode_setup_secret(value.get_secret_value())
        return value

    @field_validator('email')
    @classmethod
    def normalized_email(cls, value: str) -> str:
        normalized = normalize_email(value)
        if normalized is None:
            raise ValueError('올바른 이메일 주소를 입력해야 합니다')
        return normalized

    @field_validator('password')
    @classmethod
    def valid_password(cls, value: SecretStr) -> SecretStr:
        if not meets_password_rules(value.get_secret_value()):
            raise ValueError('암호 규칙을 충족해야 합니다')
        return value

    def digest(self) -> bytes:
        return setup_digest(decode_setup_secret(self.setup_secret.get_secret_value()))


class SetupError(BaseModel):
    model_config = ConfigDict(extra='forbid')

    code: str
    reason: str
    retryable: bool
