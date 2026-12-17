import ast

from pathlib import Path
from typing import TypeIs

import pytest

pytestmark = pytest.mark.unit

_ROUTES = Path(__file__).parents[3] / 'backend/app/console/api'
_ROUTE_METHODS = {'get', 'head', 'post', 'put', 'patch', 'delete', 'api_route'}
_TRANSACTION_CALLS = {'commit', 'rollback', 'flush', 'begin', 'begin_nested'}
_SESSION_TYPES = {'CurrentReadSession', 'CurrentSessionFactory'}


def test_console_routes_delegate_persistence_to_use_cases() -> None:
    """Keep persistence and audit orchestration outside HTTP route handlers."""
    violations: list[str] = []
    for path in _ROUTES.rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        use_cases = {
            alias.asname or alias.name
            for item in tree.body
            if isinstance(item, ast.ImportFrom) and item.module == 'backend.app.console.service'
            for alias in item.names
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                module = node.module or '' if isinstance(node, ast.ImportFrom) else ''
                for alias in node.names:
                    name = f'{module}.{alias.name}' if module else alias.name
                    if _forbidden_import(name):
                        violations.append(f'{path.name}:{node.lineno} imports {name}')
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and any(
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr in _ROUTE_METHODS
                for decorator in node.decorator_list
            ):
                if path.is_relative_to(_ROUTES / 'v1'):
                    calls = [
                        part
                        for part in ast.walk(node)
                        if isinstance(part, ast.Call)
                        and isinstance(part.func, ast.Attribute)
                        and isinstance(part.func.value, ast.Name)
                        and part.func.value.id in use_cases
                    ]
                    if len(calls) != 1:
                        violations.append(f'{path.name}:{node.lineno} invokes {len(calls)} console use cases')
                violations.extend(
                    f'{path.name}:{part.lineno} owns a transaction'
                    for part in ast.walk(node)
                    if _transaction_operation(part)
                )
    assert not violations, '\n'.join(violations)


def _forbidden_import(name: str) -> bool:
    parts = name.split('.')
    return (
        name.startswith('backend.app.system.service')
        or any(layer in parts for layer in ('crud', 'model'))
        or (name.startswith('backend.database') and name.rsplit('.', 1)[-1] not in _SESSION_TYPES)
    )


def _transaction_operation(node: ast.AST) -> TypeIs[ast.AsyncWith | ast.With | ast.Call]:
    return isinstance(node, ast.AsyncWith | ast.With) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _TRANSACTION_CALLS
    )
