from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import AfterValidator, Field, StrictBool, StrictInt, StringConstraints, model_validator

from backend.app.catalog.service import projects
from backend.app.console.schema import WireModel, WireOutput


def no_nul(value: str) -> str:
    if '\x00' in value:
        raise ValueError('NUL is not allowed')
    return value


def sut_url(value: str) -> str:
    url = urlsplit(value)
    if (
        url.scheme not in {'http', 'https'}
        or not url.hostname
        or url.username is not None
        or url.port == 0
        or any(char.isspace() or ord(char) < 32 for char in value)
        or '\\' in value
    ):
        raise ValueError('Use an HTTP or HTTPS URL without credentials')
    return value


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100), AfterValidator(no_nul)]
Markdown = Annotated[str, StringConstraints(max_length=60_000), AfterValidator(no_nul)]
SutAddress = Annotated[str, StringConstraints(min_length=1, max_length=2048), AfterValidator(sut_url)]
ProjectKey = Annotated[str, StringConstraints(pattern=projects.PROJECT_KEY_PATTERN)]
TargetName = Annotated[str, StringConstraints(max_length=64, pattern=r'^[a-z][a-z0-9_]*$')]
SecretReference = Annotated[str, StringConstraints(pattern=r'^secret://[A-Z][A-Z0-9_]{1,127}$')]


class ProjectName(WireModel):
    name: Name


class CreateProject(ProjectName):
    key: ProjectKey


class ProjectView(WireOutput):
    id: UUID
    key: ProjectKey
    name: str
    tc_count: int


class TargetInput(WireModel):
    name: TargetName
    url: SutAddress
    kind: Literal['none', 'account', 'api_key'] = 'none'
    test_account_ref: SecretReference | None = None

    @model_validator(mode='after')
    def validate_reference(self) -> TargetInput:
        if (self.kind == 'none') != (self.test_account_ref is None):
            raise ValueError('A reference is required only for a test account')
        return self


class TargetView(WireOutput, TargetInput):
    pass


class TargetListChange(WireModel):
    expected_version: StrictInt = Field(ge=0)
    targets: list[TargetInput] = Field(max_length=50)

    @model_validator(mode='after')
    def unique_names(self) -> TargetListChange:
        if len({target.name for target in self.targets}) != len(self.targets):
            raise ValueError('Target names must be unique')
        return self


class TargetList(WireOutput):
    version: int
    targets: list[TargetView]


class ProjectMember(WireOutput):
    id: UUID
    email: str
    status: str


class ProjectDetail(ProjectView):
    default_sut_urls: dict[str, str] | None
    sut_targets: TargetList | None
    accounts: list[ProjectMember]


class ProjectAssignments(WireModel):
    project_ids: list[UUID] = Field(max_length=250, json_schema_extra={'uniqueItems': True})

    @model_validator(mode='after')
    def unique_projects(self) -> ProjectAssignments:
        if len(set(self.project_ids)) != len(self.project_ids):
            raise ValueError('Project IDs must be unique')
        return self


class UserAccess(WireOutput):
    id: UUID
    email: str
    role: Literal['admin', 'user']
    project_ids: list[UUID]


class StepInput(WireModel):
    title: Name
    body_markdown: Markdown
    step_no: Annotated[StrictInt, Field(ge=1)] | None = None


class CaseInput(WireModel):
    name: Name
    outline_markdown: Markdown
    exclusive_run: StrictBool
    steps: list[StepInput] = Field(min_length=1, max_length=100)
    tool_ids: list[UUID] = Field(default_factory=list, max_length=100, json_schema_extra={'uniqueItems': True})

    @model_validator(mode='after')
    def unique_tools(self) -> CaseInput:
        if len(set(self.tool_ids)) != len(self.tool_ids):
            raise ValueError('Tool IDs must be unique')
        return self


class CaseChange(CaseInput):
    expected_revision: StrictInt = Field(ge=1)


class ToolInput(WireModel):
    name: Name
    purpose: Name
    requires_browser_session: StrictBool
    body_markdown: Markdown


class ToolChange(ToolInput):
    expected_revision: StrictInt = Field(ge=1)


class CatalogItem(WireOutput):
    id: UUID
    key: str
    name: str
    revision: int


class StepView(WireOutput):
    title: str
    body_markdown: str
    step_no: int


class CaseOutput(CatalogItem):
    outline_markdown: str
    exclusive_run: bool
    steps: list[StepView]
    tool_ids: list[UUID]


class ToolOutput(CatalogItem):
    purpose: str
    requires_browser_session: bool
    body_markdown: str


class ChangeRole(WireModel):
    role: Literal['admin', 'user']
