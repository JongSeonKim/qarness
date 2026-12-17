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
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'operations.yaml').read_text(encoding='utf-8')
)['web_cases']


# Keep source vectors intact pending the revised planning contract.
# Drop vectors dedicated to retired fields and events and project the retained system fields.
_releases = _CASES[0][2]['approvedReleases']
_retired_events = {'release_checked', 'release_approved', 'release_disabled'}
_vectors = []
for name, valid, data in _CASES:
    if name == 'SystemInfo':
        if (
            data['approvedReleases'] != _releases
            and set(data) == set(_CASES[0][2])
            and data['evidenceStorage'] == _CASES[0][2]['evidenceStorage']
        ):
            continue
        data = {key: value for key, value in data.items() if key != 'approvedReleases'}
    if name == 'AuditQuery' and data.get('event') in _retired_events:
        continue
    _vectors.append((_SCHEMAS[name], valid, data))


@pytest.mark.parametrize(('schema', 'valid', 'payload'), _vectors)
def test_operations_web_schema_vectors(schema: type[BaseModel], *, valid: bool, payload: dict[str, object]) -> None:
    """Validate the request and nested response contract against all S13 schema examples."""
    if valid:
        schema.model_validate(payload)
    else:
        with pytest.raises(ValidationError):
            schema.model_validate(payload)
