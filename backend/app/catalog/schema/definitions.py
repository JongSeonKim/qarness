from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, Field, StrictBool, StrictInt, StringConstraints, model_validator

from backend.app.catalog.domain.categories import MAX_CASE_CATEGORIES, MAX_CATEGORY_NAME, clean_category_name
from backend.common.schema import WireModel


def no_nul(value: str) -> str:
    if '\x00' in value:
        raise ValueError('NUL is not allowed')
    return value


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100), AfterValidator(no_nul)]
Markdown = Annotated[str, StringConstraints(max_length=60_000), AfterValidator(no_nul)]
NonblankMarkdown = Annotated[str, StringConstraints(max_length=60_000, pattern=r'\S'), AfterValidator(no_nul)]


class StepInput(WireModel):
    title: Name
    body_markdown: Markdown
    step_no: Annotated[StrictInt, Field(ge=1)] | None = None


# A name the server cleans before storing it, and the cleaned form it returns.
CategoryInputName = Annotated[str, AfterValidator(clean_category_name)]
CategoryName = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_CATEGORY_NAME, pattern=r'^\S+(?: \S+)*$'),
    AfterValidator(no_nul),
]


def unique_ids(value: list[UUID]) -> list[UUID]:
    if len(set(value)) != len(value):
        raise ValueError('IDs must be unique')
    return value


CategoryIds = Annotated[
    list[UUID],
    Field(max_length=MAX_CASE_CATEGORIES, json_schema_extra={'uniqueItems': True}),
    AfterValidator(unique_ids),
]


class CaseFields(WireModel):
    category_ids: CategoryIds = Field(default_factory=list)
    name: Name
    outline_markdown: Markdown
    exclusive_run: StrictBool
    steps: list[StepInput] = Field(min_length=1, max_length=100)
    tool_ids: list[UUID] = Field(default_factory=list, max_length=100, json_schema_extra={'uniqueItems': True})

    @model_validator(mode='after')
    def unique_tools(self) -> CaseFields:
        if len(set(self.tool_ids)) != len(self.tool_ids):
            raise ValueError('Tool IDs must be unique')
        return self


class CaseInput(CaseFields):
    @model_validator(mode='after')
    def new_steps_only(self) -> CaseInput:
        if any(step.step_no is not None for step in self.steps):
            raise ValueError('A new TC cannot reuse step numbers')
        return self


class ToolInput(WireModel):
    name: Name
    purpose: Name
    requires_browser_session: StrictBool
    body_markdown: NonblankMarkdown
