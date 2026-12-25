import ast
import inspect

from importlib.util import resolve_name
from pathlib import Path
from typing import TypeIs

import pytest

from fastapi.params import Depends
from fastapi.routing import iter_route_contexts

from backend.app.console.api.router import guard_unimplemented_console_route
from backend.app.console.api.v1.accounts.session import login_console, logout_console
from backend.app.console.api.v1.events import events
from backend.app.user.security import session
from backend.core.conf import settings
from backend.core.registrar import register_app
from backend.database.db import CurrentReadSession, CurrentSessionFactory

pytestmark = pytest.mark.unit

_ROUTES = Path(__file__).parents[3] / 'backend/app/console/api'
_ROUTE_METHODS = {'get', 'head', 'post', 'put', 'patch', 'delete', 'api_route'}
_TRANSACTION_CALLS = {'commit', 'rollback', 'flush', 'begin', 'begin_nested'}
_SESSION_TYPES = {'backend.database.db.CurrentReadSession', 'backend.database.db.CurrentSessionFactory'}
# Signing in has no caller yet, and the change stream checks its caller inside the transaction that subscribes.
_OWN_CALLER_CHECK = {login_console, events}
_HTTP_IMPORTS = {
    'backend.common.exception.contract_failure.ContractFailureError',
    'backend.common.http.COOKIE_NAME',
    'backend.common.http.ClientIP',
    'backend.common.http.IdempotencyKey',
    'backend.common.http.RequestId',
    'backend.common.http.install_cookie',
    'backend.common.response.contract_error.ContractError',
    'backend.common.response.openapi.OpenAPIResponses',
    'backend.common.event_stream.EventStreamResponse',
    'backend.core.audit_cursor.CurrentAuditCursorSettings',
    'backend.core.conf.settings',
    'backend.core.sut_secrets.CurrentSutResolver',
    'backend.core.system_checks.CurrentSystemContext',
    'backend.middleware.concurrency_limit_middleware.ExternalIoRoute',
    'backend.middleware.concurrency_limit_middleware.UncappedRoute',
}
_SECURITY_PREFIX = 'backend.app.user.security.'
_SECURITY_DEPENDENCIES = {
    'session.CurrentActor',
    'session.LogoutActor',
    'session.Principal',
    'session.RequireOrigin',
    'session.TabUserCheck',
    'session.require_account_owner',
    'session.require_human_credential',
    'session.requires',
    'session.requires_read',
}
_CONSOLE_IMPORTS = (
    'backend.app.console.service.',
    'backend.app.console.schema.',
    'backend.app.console.api.responses.',
)


def test_console_routes_delegate_persistence_to_use_cases() -> None:
    """Allow only console contracts and security dependencies across the route boundary."""
    violations: list[str] = []
    for path in _ROUTES.rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        package = '.'.join(('backend.app.console.api', *path.relative_to(_ROUTES).parent.parts))
        imports = [
            (node, qualified, alias)
            for node in ast.walk(tree)
            if isinstance(node, ast.Import | ast.ImportFrom)
            for qualified, alias in _imported_names(node, package)
        ]
        for node, name, _ in imports:
            if not _allowed_import(name, path):
                violations.append(f'{path.name}:{node.lineno} imports {name}')
        use_cases = {
            alias
            for node, name, alias in imports
            if node in tree.body and name.startswith('backend.app.console.service.')
        }
        security = {alias for _, name, alias in imports if name.startswith(_SECURITY_PREFIX)}
        for node in ast.walk(tree):
            if not _is_route(node):
                continue
            # The signature declares dependencies and their permissions; only the body can bypass them.
            calls = [part for statement in node.body for part in ast.walk(statement) if isinstance(part, ast.Call)]
            if path.is_relative_to(_ROUTES / 'v1'):
                count = sum(
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id in use_cases
                    for call in calls
                )
                if count != 1:
                    violations.append(f'{path.name}:{node.lineno} invokes {count} console use cases')
            violations.extend(
                f'{path.name}:{call.lineno} calls a security dependency directly'
                for call in calls
                if isinstance(call.func, ast.Name) and call.func.id in security
            )
            violations.extend(
                f'{path.name}:{part.lineno} owns a transaction'
                for part in ast.walk(node)
                if _transaction_operation(part)
            )
    assert not violations, '\n'.join(violations)


def test_console_routes_declare_their_caller_first() -> None:
    """The caller is authorized before anything else a route takes, and every write checks the request origin."""
    violations: list[str] = []
    kinds = (CurrentReadSession, CurrentSessionFactory)
    routes = [
        route
        for route in iter_route_contexts(register_app().routes)
        if (route.path or '').startswith(settings.console_api_path) and route.endpoint is not None
    ]
    assert routes
    for route in routes:
        assert route.endpoint is not None
        methods = route.methods or set()
        name = f'{sorted(methods)} {route.path}'
        # Whatever the session module supplies to the signature is the caller.
        callers = [
            (position, parameter.name, mark.dependency)
            for position, parameter in enumerate(inspect.signature(route.endpoint).parameters.values())
            for mark in getattr(parameter.annotation, '__metadata__', ())
            if isinstance(mark, Depends) and getattr(mark.dependency, '__module__', None) == session.__name__
        ]
        declared = [(position, parameter) for position, parameter, _ in callers]
        if route.endpoint not in _OWN_CALLER_CHECK and declared != [(0, 'actor')]:
            violations.append(f'{name} declares {declared}')
        # The reserved URLs answer 404 to every method and write nothing.
        writes = not methods <= {'GET', 'HEAD'} and route.endpoint is not guard_unimplemented_console_route
        if writes and session.RequireOrigin not in getattr(route, 'dependencies', ()):
            violations.append(f'{name} does not check the origin')
        # A write authorizes in its own session. Sign-out may have none to check, so it reads the shared snapshot.
        for *_, dependency in callers if writes and route.endpoint is not logout_console else ():
            got = [p.annotation for p in inspect.signature(dependency).parameters.values() if p.annotation in kinds]
            if got != [CurrentSessionFactory]:
                violations.append(f'{name} authorizes a write as a read')
    assert not violations, '\n'.join(violations)


def _imported_names(node: ast.Import | ast.ImportFrom, package: str) -> list[tuple[str, str]]:
    if isinstance(node, ast.Import):
        return [(alias.name, alias.asname or alias.name.split('.')[0]) for alias in node.names]
    module = resolve_name('.' * node.level + (node.module or ''), package)
    return [(f'{module}.{alias.name}', alias.asname or alias.name) for alias in node.names]


def _allowed_import(name: str, path: Path) -> bool:
    if name.startswith(_SECURITY_PREFIX):
        return name.removeprefix(_SECURITY_PREFIX) in _SECURITY_DEPENDENCIES
    if name == 'backend.app' or name.startswith('backend.app.'):
        return (
            any(name.startswith(prefix) for prefix in _CONSOLE_IMPORTS)
            or (path == _ROUTES / 'router.py' and name.startswith('backend.app.console.api.v1.'))
        ) and not name.endswith('.*')
    if name == 'backend.database' or name.startswith('backend.database.'):
        return name in _SESSION_TYPES
    if name == 'backend' or name.startswith('backend.'):
        return name in _HTTP_IMPORTS
    return True


def _is_route(node: ast.AST) -> TypeIs[ast.FunctionDef | ast.AsyncFunctionDef]:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in _ROUTE_METHODS
        for decorator in node.decorator_list
    )


def _transaction_operation(node: ast.AST) -> TypeIs[ast.AsyncWith | ast.With | ast.Call]:
    return isinstance(node, ast.AsyncWith | ast.With) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _TRANSACTION_CALLS
    )
