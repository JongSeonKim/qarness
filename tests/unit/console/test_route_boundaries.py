import ast

from importlib.util import resolve_name
from pathlib import Path
from typing import TypeIs

import pytest

pytestmark = pytest.mark.unit

_ROUTES = Path(__file__).parents[3] / 'backend/app/console/api'
_ROUTE_METHODS = {'get', 'head', 'post', 'put', 'patch', 'delete', 'api_route'}
_TRANSACTION_CALLS = {'commit', 'rollback', 'flush', 'begin', 'begin_nested'}
_SESSION_TYPES = {'backend.database.db.CurrentReadSession', 'backend.database.db.CurrentSessionFactory'}
_HTTP_IMPORTS = {
    'backend.common.exception.contract_failure.ContractFailureError',
    'backend.common.http.COOKIE_NAME',
    'backend.common.http.ClientIP',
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
    'session.AuthorizedWrite',
    'session.CurrentActor',
    'session.LogoutActor',
    'session.Principal',
    'session.ProjectItemReader',
    'session.ProjectManager',
    'session.ProjectReader',
    'session.QAReader',
    'session.ReadActor',
    'session.RequireOrigin',
    'session.SystemReader',
    'session.TabUserCheck',
    'session.UserManager',
    'session.authorize_project_read',
    'session.authorize_qa_read',
    'session.require_account_owner',
    'session.require_human_credential',
}
_WRITE_DEPENDENCIES = {
    'backend.app.console.api.authorized_writes.AddCasesWrite',
    'backend.app.console.api.authorized_writes.ChangeInboxWrite',
    'backend.app.console.api.authorized_writes.ReplaceAssigneesWrite',
    'backend.app.console.api.authorized_writes.RequestRunsWrite',
    'backend.app.console.api.authorized_writes.CancelRunWrite',
    'backend.app.console.api.authorized_writes.StopRunWrite',
    'backend.app.console.api.authorized_writes.CleanUpRunWrite',
    'backend.app.console.api.authorized_writes.RoundWrite',
    'backend.app.console.api.authorized_writes.AuthorKeyWrite',
    'backend.app.console.api.authorized_writes.ProposalDecisionWrite',
    'backend.app.console.api.authorized_writes.IssueAuthorKeyWrite',
    'backend.app.console.api.authorized_writes.ChangePasswordWrite',
    'backend.app.console.api.authorized_writes.CreateUserWrite',
    'backend.app.console.api.authorized_writes.ReissuePasswordWrite',
    'backend.app.console.api.authorized_writes.CreateProjectWrite',
    'backend.app.console.api.authorized_writes.RenameProjectWrite',
    'backend.app.console.api.authorized_writes.ReplaceSutTargetsWrite',
    'backend.app.console.api.authorized_writes.ChangeProjectAssignmentsWrite',
    'backend.app.console.api.authorized_writes.ChangeRoleWrite',
    'backend.app.console.api.authorized_writes.CreateCaseWrite',
    'backend.app.console.api.authorized_writes.EditCaseWrite',
    'backend.app.console.api.authorized_writes.CreateCategoryWrite',
    'backend.app.console.api.authorized_writes.RenameCategoryWrite',
    'backend.app.console.api.authorized_writes.DeleteCategoryWrite',
    'backend.app.console.api.authorized_writes.CreateToolWrite',
    'backend.app.console.api.authorized_writes.EditToolWrite',
    'backend.app.console.api.authorized_writes.PairingApproveWrite',
    'backend.app.console.api.authorized_writes.PairingCancelWrite',
    'backend.app.console.api.authorized_writes.DeviceCodeWrite',
    'backend.app.console.api.authorized_writes.CreateProfileWrite',
    'backend.app.console.api.authorized_writes.UpdateProfileWrite',
    'backend.app.console.api.authorized_writes.ArchiveProfileWrite',
    'backend.app.console.api.authorized_writes.ProviderChangeWrite',
    'backend.app.console.api.authorized_writes.ChooseProfileWrite',
    'backend.app.console.api.authorized_writes.RevokeDeviceWrite',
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
            calls = [part for part in ast.walk(node) if isinstance(part, ast.Call)]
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


def _imported_names(node: ast.Import | ast.ImportFrom, package: str) -> list[tuple[str, str]]:
    if isinstance(node, ast.Import):
        return [(alias.name, alias.asname or alias.name.split('.')[0]) for alias in node.names]
    module = resolve_name('.' * node.level + (node.module or ''), package)
    return [(f'{module}.{alias.name}', alias.asname or alias.name) for alias in node.names]


def _allowed_import(name: str, path: Path) -> bool:
    if name == 'backend.app.user.security.session.authorize_write':
        return path == _ROUTES / 'authorized_writes.py'
    if name in _WRITE_DEPENDENCIES:
        return True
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
