from pathlib import Path

import pytest
import yaml

from pydantic import BaseModel, ValidationError

from backend.app.console.schema import audit, system

pytestmark = pytest.mark.unit

_SCHEMAS = {
    model.__name__: model
    for model in (
        audit.AuditQuery,
        audit.AuditItem,
        audit.AuditPage,
        system.SystemInfo,
        system.DatabaseStatus,
        system.EvidenceStorageStatus,
    )
}
_CASES = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'operations.yaml').read_text(encoding='utf-8')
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
