import pytest

from pydantic import ValidationError

from tests.support.catalog_contract import CASES, schema_adapter


@pytest.mark.parametrize(
    ('schema', 'valid', 'payload'), [row for row in CASES['web_cases'] if row[0] not in {'AuditItem', 'AuditQuery'}]
)
def test_catalog_web_cases(schema: str, *, valid: bool, payload: object) -> None:
    """Validate the same input and output shapes independently of the database."""
    adapter = schema_adapter(schema)
    if valid:
        adapter.validate_python(payload, by_alias=True, by_name=False)
    else:
        with pytest.raises(ValidationError):
            adapter.validate_python(payload, by_alias=True, by_name=False)
