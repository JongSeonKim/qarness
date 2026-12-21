from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints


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


class CategoryResult(AuthorModel):
    id: UUID
    name: str


class Results[T: (ProjectResult, CategoryResult, Definition)](AuthorModel):
    items: list[T] = Field(max_length=50)
    next_cursor: UUID | None


class Pending(AuthorModel):
    proposal_id: UUID
    state: Literal['pending'] = 'pending'


type ToolResult = (
    Guide
    | ProjectResult
    | Definition
    | Results[ProjectResult]
    | Results[CategoryResult]
    | Results[Definition]
    | Pending
)
