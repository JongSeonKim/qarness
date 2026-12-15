import ast

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


def absolute_imports(tree: ast.AST) -> Iterator[tuple[str, int]]:
    """Yield absolute import names and source line numbers."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                yield f'{node.module}.{alias.name}', node.lineno
