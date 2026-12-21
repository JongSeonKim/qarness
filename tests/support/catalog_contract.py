from pathlib import Path

import yaml

from pydantic import TypeAdapter

from backend.app.console.schema import catalog

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / 'fixtures' / 'contracts' / 'catalog.yaml').read_text(encoding='utf-8')
)
_COLLECTIONS = {
    'ProjectList': TypeAdapter(list[catalog.ProjectView]),
    'ManagedProjectList': TypeAdapter(list[catalog.ManagedProject]),
    'CaseList': TypeAdapter(list[catalog.CatalogItem]),
    'CategoryList': TypeAdapter(list[catalog.CategoryItem]),
    'ToolList': TypeAdapter(list[catalog.ToolListItem]),
    'UserAccessList': TypeAdapter(list[catalog.UserAccess]),
}


def schema_adapter(schema: str) -> TypeAdapter:
    """Resolve the application validator for a catalog contract vector."""
    return _COLLECTIONS.get(schema) or TypeAdapter(getattr(catalog, schema))
