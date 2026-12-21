from typing import TYPE_CHECKING

from backend.app.catalog.domain.test_cases import CaseContent, Step
from backend.app.catalog.domain.tools import ToolContent
from backend.app.catalog.schema.definitions import CaseFields, CaseInput, ToolInput

if TYPE_CHECKING:
    from backend.app.catalog.domain.categories import CategoryRef
    from backend.app.catalog.domain.test_cases import CaseView
    from backend.app.catalog.domain.tools import ToolView


def case_content(body: CaseFields) -> CaseContent:
    return CaseContent(
        body.name,
        body.outline_markdown,
        body.exclusive_run,
        tuple(Step(step.title, step.body_markdown, step.step_no) for step in body.steps),
        tuple(sorted(body.tool_ids)),
        tuple(sorted(body.category_ids)),
    )


def tool_content(body: ToolInput) -> ToolContent:
    return ToolContent(body.name, body.purpose, body.requires_browser_session, body.body_markdown)


def parse_case_replacement(payload: dict[str, object], *, new: bool) -> tuple[CaseContent, dict[str, object]]:
    body = (CaseInput if new else CaseFields).model_validate(payload)
    return case_content(body), body.model_dump(mode='json', by_alias=True)


def keeps_categories(payload: dict[str, object]) -> bool:
    """A replacement without ``categoryIds`` keeps the categories of its base revision."""
    return 'categoryIds' not in payload


def category_fields(refs: tuple[CategoryRef, ...]) -> dict[str, object]:
    return {
        'categoryIds': [str(ref.id) for ref in refs],
        'categories': [{'id': str(ref.id), 'name': ref.name} for ref in refs],
    }


def parse_stored_case_replacement(payload: dict[str, object], *, new: bool) -> CaseContent:
    """Read a saved proposal back as input, leaving out the names recorded at submission."""
    return parse_case_replacement({key: value for key, value in payload.items() if key != 'categories'}, new=new)[0]


def parse_tool_replacement(payload: dict[str, object]) -> tuple[ToolContent, dict[str, object]]:
    body = ToolInput.model_validate(payload)
    return tool_content(body), body.model_dump(mode='json', by_alias=True)


def case_body(case: CaseView) -> dict[str, object]:
    content = case.content
    return {
        'name': content.name,
        'outlineMarkdown': content.outline_markdown,
        'exclusiveRun': content.exclusive_run,
        **category_fields(case.categories),
        'steps': [
            {'title': step.title, 'bodyMarkdown': step.body_markdown, 'stepNo': step.step_no} for step in content.steps
        ],
        'toolIds': list(content.tool_ids),
    }


def tool_body(tool: ToolView) -> dict[str, object]:
    content = tool.content
    return {
        'name': content.name,
        'purpose': content.purpose,
        'requiresBrowserSession': content.requires_browser_session,
        'bodyMarkdown': content.body_markdown,
    }
