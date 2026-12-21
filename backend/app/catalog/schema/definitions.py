import unicodedata

from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, Field, StrictBool, StrictInt, StringConstraints, model_validator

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


def clean_category(value: str | None) -> str | None:
    if value is None:
        return None
    name = ' '.join(unicodedata.normalize('NFC', no_nul(value)).split())
    if len(name) > 50:
        raise ValueError('Category exceeds 50 characters')
    return name or None


def stored_category(value: str | None) -> str | None:
    if clean_category(value) != value:
        raise ValueError('Invalid stored category')
    return value


Category = Annotated[str | None, AfterValidator(stored_category)]


class CaseFields(WireModel):
    category: Annotated[str | None, AfterValidator(clean_category)] = None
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
