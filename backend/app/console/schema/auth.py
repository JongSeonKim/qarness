"""콘솔 로그인 입력과 현재 사용자 응답."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class LoginInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)

    email: Annotated[str, Field(max_length=320)]
    password: Annotated[SecretStr, Field(max_length=1024)]


class CurrentUserView(BaseModel):
    account_id: UUID = Field(serialization_alias='accountId')
    email: str
    roles: list[str]
    permissions: list[str]
