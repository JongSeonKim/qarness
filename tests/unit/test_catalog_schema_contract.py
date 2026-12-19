import pytest

from pydantic import ValidationError

from backend.app.console.schema import catalog
from tests.support.catalog_contract import CASES, schema_adapter


@pytest.mark.parametrize(('schema', 'valid', 'payload'), CASES['web_cases'])
def test_catalog_web_cases(schema: str, *, valid: bool, payload: object) -> None:
    """Validate the same input and output shapes independently of the database."""
    adapter = schema_adapter(schema)
    if valid:
        adapter.validate_python(payload, by_alias=True, by_name=False)
    else:
        with pytest.raises(ValidationError):
            adapter.validate_python(payload, by_alias=True, by_name=False)


def test_catalog_detail_schemas_exclude_list_fields() -> None:
    """Keep list-only fields out of detail response schemas."""
    assert {'tools', 'updatedAt'}.isdisjoint(catalog.CaseOutput.model_json_schema()['properties'])


@pytest.mark.parametrize('schema', ['ToolInput', 'ToolChange'])
def test_tool_usage_preserves_surrounding_whitespace(schema: str) -> None:
    """Keep surrounding whitespace in a valid Tool usage value."""
    payload = {
        'name': '검색',
        'purpose': '목록 조회',
        'requiresBrowserSession': True,
        'bodyMarkdown': '  # 사용법\n',
    }
    if schema == 'ToolChange':
        payload['expectedRevision'] = 1
    validated = schema_adapter(schema).validate_python(payload, by_alias=True, by_name=False)
    assert validated.body_markdown == payload['bodyMarkdown']
