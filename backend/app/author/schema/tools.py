from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, ValidationError

from backend.common.exception.contract_failure import ContractFailureError


class AuthorModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class GuideArgs(AuthorModel):
    pass


class Page(AuthorModel):
    cursor: Annotated[
        str, StringConstraints(pattern=r'^(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})?$')
    ] = ''
    size: StrictInt = Field(default=50, ge=1, le=50)


class Project(AuthorModel):
    project_id: UUID


class ProjectPage(Page, Project):
    pass


class Asset(Project):
    id: UUID


class Guide(AuthorModel):
    role: Literal['author'] = 'author'
    revision: int = Field(ge=1)
    body: str


class ProjectResult(AuthorModel):
    id: UUID
    name: str
    project_key: str = Field(pattern=r'^[A-Z][A-Z0-9]{1,11}$')


class Definition(AuthorModel):
    entity: Literal['tc', 'tool']
    id: UUID
    project_id: UUID
    key: str
    revision: int = Field(ge=1)
    body: dict[str, object]


class Results[T: (ProjectResult, Definition)](AuthorModel):
    items: list[T] = Field(max_length=50)
    next_cursor: UUID | None

    @classmethod
    def from_rows(cls, rows: list[T], size: int) -> Self:
        cursor = rows[size - 1].id if len(rows) > size else None
        return build_result(cls, items=rows[:size], next_cursor=cursor)


class Pending(AuthorModel):
    proposal_id: UUID
    state: Literal['pending'] = 'pending'


type ToolResult = Guide | ProjectResult | Definition | Results[ProjectResult] | Results[Definition] | Pending


def parse_arguments[T: AuthorModel](model: type[T], payload: dict[str, object]) -> T:
    try:
        return model.model_validate(payload)
    except ValidationError:
        raise ContractFailureError('INVALID_PAYLOAD') from None


def build_result[T: AuthorModel](model: type[T], **fields: object) -> T:
    try:
        return model.model_validate(fields)
    except ValidationError:
        raise ContractFailureError('UNAVAILABLE') from None
