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
    assert 'usedByTcCount' not in catalog.ToolOutput.model_json_schema()['properties']
