from pathlib import Path

import yaml

from pydantic import TypeAdapter

from backend.app.console.schema import catalog, operations

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / 'fixtures' / 'contracts' / 'catalog.yaml').read_text(encoding='utf-8')
)
_COLLECTIONS = {
    'ProjectList': list[catalog.ProjectView],
    'CaseList': list[catalog.CatalogItem],
    'ToolList': list[catalog.ToolOutput],
    'UserAccessList': list[catalog.UserAccess],
    'AuditQuery': operations.AuditQuery,
    'AuditItem': operations.AuditItem,
}


def schema_adapter(schema: str) -> TypeAdapter:
    """Resolve the application validator for a catalog contract vector."""
    return TypeAdapter(_COLLECTIONS.get(schema) or getattr(catalog, schema))
