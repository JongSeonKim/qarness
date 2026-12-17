from pathlib import Path

import pytest
import yaml

from pydantic import BaseModel, ValidationError

from backend.app.console.schema import operations

pytestmark = pytest.mark.unit

_SCHEMAS = {
    model.__name__: model
    for model in (
        operations.AuditQuery,
        operations.AuditItem,
        operations.AuditPage,
        operations.SystemInfo,
        operations.DatabaseStatus,
        operations.EvidenceStorageStatus,
    )
}
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'e05_operations.yaml').read_text(encoding='utf-8')
)['web_cases']


@pytest.mark.parametrize(
    ('schema', 'valid', 'payload'), [(_SCHEMAS[name], valid, data) for name, valid, data in _CASES]
)
def test_operations_web_schema_vectors(schema: type[BaseModel], *, valid: bool, payload: dict[str, object]) -> None:
    """Validate the request and nested response contract against all S13 schema examples."""
    if valid:
        schema.model_validate(payload)
    else:
        with pytest.raises(ValidationError):
            schema.model_validate(payload)
