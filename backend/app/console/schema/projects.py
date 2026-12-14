"""프로젝트·SUT 콘솔 요청과 응답."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator

from backend.app.catalog.domain.project_key import PROJECT_KEY_PATTERN

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r'^[^\x00]+$')]


class ProjectRename(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    name: Name


class ProjectCreate(ProjectRename):
    project_key: Annotated[str, Field(alias='projectKey', pattern=PROJECT_KEY_PATTERN)]


class ProjectView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_key: str = Field(serialization_alias='projectKey')
    name: str


class ProjectList(BaseModel):
    items: list[ProjectView]
    show_create_project: bool = Field(serialization_alias='showCreateProject')
    show_request_invite: bool = Field(serialization_alias='showRequestInvite')


class SutTargetView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    url: str
    test_account_ref: str | None = Field(serialization_alias='testAccountRef')


class SutTargetInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    name: Name
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2083)]
    test_account_ref: Annotated[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512, pattern=r'^[^\x00]+$')]
        | None,
        Field(alias='testAccountRef', description='테스트 계정의 비밀 참조 이름'),
    ] = None

    @field_validator('url')
    @classmethod
    def validate_url(cls, value: str) -> str:
        url = HttpUrl(value)
        if url.username is not None or url.password is not None:
            raise ValueError('URL에 로그인 정보를 포함할 수 없습니다')
        return str(url)


class SutTargetReplace(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    expected_version: Annotated[int, Field(alias='expectedVersion', ge=0)]
    targets: list[SutTargetInput]

    @field_validator('targets')
    @classmethod
    def unique_names(cls, targets: list[SutTargetInput]) -> list[SutTargetInput]:
        if len({target.name for target in targets}) != len(targets):
            raise ValueError('같은 이름의 테스트 대상을 여러 번 등록할 수 없습니다')
        return targets


class SutTargetList(BaseModel):
    version: int
    targets: list[SutTargetView]
