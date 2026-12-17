import ast
import importlib

from pathlib import Path


def test_services_publish_domain_values_instead_of_database_members() -> None:
    """Guard the public service surface, including imports used only by type checkers."""
    root = Path(__file__).resolve().parents[2]
    violations = []
    for path in (root / 'backend/app').glob('*/service/**/*.py'):
        name = '.'.join(path.relative_to(root).with_suffix('').parts).removesuffix('.__init__')
        module = importlib.import_module(name)
        for member, value in vars(module).items():
            origin = getattr(value, '__module__', '')
            if (
                not member.startswith('_')
                and origin.startswith('backend.app.')
                and ('.crud.' in origin or '.model.' in origin)
            ):
                violations.append(f'{name}.{member} comes from {origin}')

        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom) and node.module:
                parts = node.module.split('.')
                if 'crud' in parts[:-1]:
                    violations.append(f'{name}:{node.lineno} imports a member directly from {node.module}')
                if any(alias.name == 'crud' for alias in node.names) or (
                    parts[-1] == 'crud' and any(alias.asname != f'{alias.name}_crud' for alias in node.names)
                ):
                    violations.append(f'{name}:{node.lineno} imports a CRUD package without a module name')
    assert violations == []
