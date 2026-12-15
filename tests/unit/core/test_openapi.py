import json

from typing import TYPE_CHECKING

import pytest

from fastapi import APIRouter, FastAPI
from starlette.routing import Route

from backend.core import registrar
from backend.core.export_openapi import main as export_openapi
from backend.utils.openapi import ensure_unique_route_names, simplify_operation_ids

if TYPE_CHECKING:
    from backend.common.response.openapi import OpenAPIResponses

pytestmark = pytest.mark.unit


def _endpoint() -> None:
    return None


def test_simplify_operation_ids_included_routers() -> None:
    """Use route names for operation IDs under each resolved version and resource prefix."""
    app = FastAPI()
    resource = APIRouter()
    resource.add_api_route('/items', _endpoint, name='list_items', methods=['GET'])
    outer = APIRouter()
    outer.include_router(resource, prefix='/example')
    app.include_router(outer, prefix='/api/v1')

    simplify_operation_ids(app)

    assert app.openapi()['paths']['/api/v1/example/items']['get']['operationId'] == 'list_items'


def test_ensure_unique_route_names_across_features() -> None:
    """Reject the same operation name in distinct feature routers."""
    app = FastAPI()
    for prefix in ('/first', '/second'):
        router = APIRouter()
        router.add_api_route('/items', _endpoint, name='list_items', methods=['GET'])
        app.include_router(router, prefix=prefix)

    with pytest.raises(ValueError, match='Non-unique route name: list_items'):
        ensure_unique_route_names(app)


def test_shared_responses_on_feature_operations(monkeypatch: pytest.MonkeyPatch) -> None:
    """Publish shared responses on every registered feature operation with simplified names."""

    def include_features(app: FastAPI, *, responses: OpenAPIResponses) -> None:
        # Supply a contract response for these test-only routers.
        responses[409] = {'description': 'Conflict'}
        for area in ('first', 'second'):
            resource = APIRouter()
            resource.add_api_route('/items', _endpoint, methods=['GET'], name=f'list_{area}')
            app.include_router(resource, prefix=f'/api/v1/{area}', responses=responses)

    monkeypatch.setattr(registrar, 'include_routers', include_features)

    paths = registrar.register_app().openapi()['paths']

    for area in ('first', 'second'):
        operation = paths[f'/api/v1/{area}/items']['get']
        assert operation['operationId'] == f'list_{area}'
        assert operation['responses']['409']['description'] == 'Conflict'


def test_export_openapi_uses_configured_app(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Set docs paths from configuration and export the same schema without running a server."""
    for setting, path in (
        ('FASTAPI_DOCS_URL', '/custom/docs'),
        ('FASTAPI_REDOC_URL', '/custom/redoc'),
        ('FASTAPI_OPENAPI_URL', '/custom/schema'),
    ):
        monkeypatch.setattr(registrar.settings, setting, path)
    app = registrar.register_app()
    assert {route.path for route in app.routes if isinstance(route, Route)} >= {
        '/custom/docs',
        '/custom/redoc',
        '/custom/schema',
    }

    export_openapi()

    assert json.loads(capsys.readouterr().out) == app.openapi()
    assert app.openapi()['paths'] == {}
