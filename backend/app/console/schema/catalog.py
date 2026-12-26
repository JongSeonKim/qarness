from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from pydantic import AfterValidator, Field, StrictBool, StrictInt, StringConstraints, model_validator

from backend.app.catalog.schema.definitions import CaseFields as CaseFields
from backend.app.catalog.schema.definitions import CaseInput as CaseInput
from backend.app.catalog.schema.definitions import CategoryIds, CategoryInputName, CategoryName, Markdown, Name
from backend.app.catalog.schema.definitions import ToolInput as ToolInput
from backend.app.catalog.service import projects
from backend.app.console.schema import WireModel, WireOutput
from backend.app.console.schema.accounts import EmailOutput  # ruff:ignore[typing-only-first-party-import]
from backend.app.console.schema.timestamps import UtcOutput  # ruff:ignore[typing-only-first-party-import]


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


SutAddress = Annotated[str, StringConstraints(min_length=1, max_length=2048), AfterValidator(sut_url)]
ProjectKey = Annotated[str, StringConstraints(pattern=projects.PROJECT_KEY_PATTERN)]
TargetName = Annotated[str, StringConstraints(max_length=64, pattern=r'^[a-z][a-z0-9_]*$')]
SecretReference = Annotated[str, StringConstraints(pattern=r'^secret://[A-Z][A-Z0-9_]{1,127}$')]
DefaultSutUrls = Annotated[dict[TargetName, SutAddress], Field(min_length=1, max_length=50)] | None


class ProjectName(WireModel):
    name: Name


class CreateProject(ProjectName):
    key: ProjectKey


class ProjectView(WireOutput):
    id: UUID
    key: ProjectKey
    name: Name
    tc_count: int = Field(ge=0)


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
    kind: Literal['none', 'account', 'api_key']
    test_account_ref: SecretReference | None


class TargetListChange(WireModel):
    expected_version: StrictInt = Field(ge=0)
    targets: list[TargetInput] = Field(max_length=50)

    @model_validator(mode='after')
    def unique_names(self) -> TargetListChange:
        if len({target.name for target in self.targets}) != len(self.targets):
            raise ValueError('Target names must be unique')
        return self


class TargetList(WireOutput):
    version: int = Field(ge=0)
    targets: list[TargetView] = Field(max_length=50)


class ProjectMember(WireOutput):
    id: UUID
    email: str
    status: Literal['active', 'disabled']


class ProjectDetail(ProjectView):
    default_sut_urls: DefaultSutUrls
    sut_targets: TargetList | None
    accounts: list[ProjectMember]

    @model_validator(mode='after')
    def validate_management_fields(self) -> ProjectDetail:
        if self.sut_targets is None and self.accounts:
            raise ValueError('Account details require management fields')
        if bool(self.sut_targets and self.sut_targets.targets) != (self.default_sut_urls is not None):
            raise ValueError('Default addresses require SUT targets')
        return self


class ManagedProject(ProjectView):
    default_sut_urls: DefaultSutUrls


class ProjectAssignments(WireModel):
    expected_project_ids: list[UUID] = Field(max_length=250, json_schema_extra={'uniqueItems': True})
    project_ids: list[UUID] = Field(max_length=250, json_schema_extra={'uniqueItems': True})

    @model_validator(mode='after')
    def unique_projects(self) -> ProjectAssignments:
        if any(len(set(ids)) != len(ids) for ids in (self.expected_project_ids, self.project_ids)):
            raise ValueError('Project IDs must be unique')
        return self


class UserAccess(WireOutput):
    id: UUID
    email: str
    role: Literal['admin', 'user']
    project_ids: list[UUID]


class CaseChange(CaseFields):
    expected_revision: StrictInt = Field(ge=1)


class ToolChange(ToolInput):
    expected_revision: StrictInt = Field(ge=1)


class CategoryCreate(WireModel):
    name: CategoryInputName


class CategoryRename(WireModel):
    name: CategoryInputName
    expected_name: CategoryName


class CategoryDelete(WireModel):
    expected_name: CategoryName
    expected_tc_count: StrictInt = Field(ge=0)


class CategoryDeleted(WireOutput):
    removed_count: int = Field(ge=0)


class CategoryRef(WireOutput):
    id: UUID
    name: CategoryName


class CategoryItem(CategoryRef):
    tc_count: int = Field(ge=0)


class CatalogFields(WireOutput):
    id: UUID
    key: Name
    name: Name
    revision: int = Field(ge=1)


class CaseCategories(WireOutput):
    category_ids: CategoryIds
    categories: list[CategoryRef] = Field(max_length=10, json_schema_extra={'uniqueItems': True})

    @model_validator(mode='after')
    def matching_categories(self) -> CaseCategories:
        if [item.id for item in self.categories] != self.category_ids:
            raise ValueError('Category names must cover the same IDs')
        return self


class ReferencedTool(WireOutput):
    id: UUID
    name: Name


class CatalogItem(CatalogFields, CaseCategories):
    tools: list[ReferencedTool] = Field(max_length=100, json_schema_extra={'uniqueItems': True})
    updated_at: UtcOutput

    @model_validator(mode='after')
    def unique_tools(self) -> CatalogItem:
        if len({tool.id for tool in self.tools}) != len(self.tools):
            raise ValueError('Referenced tools must be unique')
        return self


class StepView(WireOutput):
    title: str
    body_markdown: str
    step_no: int = Field(ge=1)


class CaseOutput(CatalogFields, CaseCategories):
    key: Annotated[str, StringConstraints(pattern=r'^[A-Z][A-Z0-9]{1,11}-[0-9]{3,}$')]
    outline_markdown: Markdown
    exclusive_run: StrictBool
    steps: list[StepView] = Field(min_length=1, max_length=100)
    tool_ids: list[UUID] = Field(max_length=100, json_schema_extra={'uniqueItems': True})


class ToolOutput(CatalogFields):
    purpose: str
    requires_browser_session: bool
    body_markdown: str


class RevisionSaveFields(WireOutput):
    saved_by_email: EmailOutput
    saved_at: UtcOutput


class CaseDetail(CaseOutput, RevisionSaveFields):
    pass


class ToolDetail(ToolOutput, RevisionSaveFields):
    pass


class ToolListItem(ToolOutput):
    used_by_tc_count: int = Field(ge=0)


class ChangeRole(WireModel):
    role: Literal['admin', 'user']
