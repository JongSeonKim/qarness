"""S13 초대 관리와 S2 초대 가입의 입력 및 응답."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from backend.app.user.domain.credentials import MIN_PASSWORD_LENGTH, meets_password_rules, normalize_email
from backend.app.user.domain.invite import InviteState


class InviteCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    email: Annotated[str, Field(max_length=320, json_schema_extra={'format': 'email'})]
    expires_in_days: Annotated[int, Field(alias='expiresInDays', ge=1, le=14)] = 7
    project_ids: Annotated[set[Annotated[UUID, Field(strict=False)]], Field(alias='projectIds', strict=False)]

    @field_validator('email')
    @classmethod
    def normalized_email(cls, value: str) -> str:
        normalized = normalize_email(value)
        if normalized is None:
            raise ValueError('올바른 이메일 주소를 입력해야 합니다')
        return normalized


class InviteToken(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)

    token: Annotated[SecretStr, Field(max_length=256)]

    @field_validator('token')
    @classmethod
    def ascii_token(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().isascii():
            raise ValueError('올바른 초대 토큰을 입력해야 합니다')
        return value


class InviteAccept(InviteToken):
    password: Annotated[SecretStr, Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)]

    @field_validator('password')
    @classmethod
    def valid_password(cls, value: SecretStr) -> SecretStr:
        if not meets_password_rules(value.get_secret_value()):
            raise ValueError('암호 규칙을 충족해야 합니다')
        return value


class InviteView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    expires_at: datetime = Field(serialization_alias='expiresAt')
    state: InviteState


class InviteCreated(InviteView):
    token: str
    link: str


class InviteInspection(BaseModel):
    state: InviteState
    email: str | None = None


class AccountProjectList(BaseModel):
    project_ids: list[UUID] = Field(serialization_alias='projectIds')
