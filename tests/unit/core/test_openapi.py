import json

import pytest

from fastapi import APIRouter, FastAPI
from starlette.routing import Route

from backend.core import registrar
from backend.core.export_openapi import main as export_openapi
from backend.utils.openapi import ensure_unique_route_names, simplify_operation_ids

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
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    app = registrar.register_app()
    assert {route.path for route in app.routes if isinstance(route, Route)} >= {
        '/custom/docs',
        '/custom/redoc',
        '/custom/schema',
    }

    export_openapi()

    assert json.loads(capsys.readouterr().out) == app.openapi()


def test_exported_password_constraints(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Publish distinct lengths for existing and new passwords and the contracted character constraints."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    export_openapi()
    schemas = json.loads(capsys.readouterr().out)['components']['schemas']

    for name in ('ChangeOwnPassword', 'ChangeTemporaryPassword'):
        schema = schemas[name]['properties']['newPassword']
        assert (schema['minLength'], schema['maxLength']) == (8, 64)
        assert schema['writeOnly'] is True
        assert schema['allOf'] == [
            {'pattern': '[A-Za-z]'},
            {'pattern': '[0-9]'},
            {'not': {'pattern': r'[\uD800-\uDFFF]'}},
        ]

    for name, field in (('Login', 'password'), ('ChangeOwnPassword', 'currentPassword')):
        schema = schemas[name]['properties'][field]
        assert (schema['minLength'], schema['maxLength']) == (1, 1024)


def test_console_errors_are_not_published_in_the_framework_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    """Declare 422 on every console operation that takes input, as the console answers with its own error."""
    monkeypatch.setattr(registrar, 'register_logger', lambda: None)
    paths = registrar.register_app().openapi()['paths']

    undeclared = [
        operation['operationId']
        for path, operations in paths.items()
        if path.startswith('/api/v1/console/')
        for operation in operations.values()
        if 'HTTPValidationError' in json.dumps(operation)
    ]

    assert undeclared == []
