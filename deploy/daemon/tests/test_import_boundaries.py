import itertools
import re
import subprocess
import sys

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.unit


@pytest.fixture
def package_tree(tmp_path: Path) -> Path:
    """Create isolated package roots for the production Import Linter configuration."""
    for package in ('backend', 'qarness_daemon', 'qarness_exec', 'qarness_protocol', 'qarness_release'):
        folder = tmp_path / package
        folder.mkdir()
        (folder / '__init__.py').touch()
    return tmp_path


def _lint_rejected_imports(root: Path, contract: str) -> str:
    result = subprocess.run(
        [
            sys.executable,
            '-c',
            'from importlinter.cli import lint_imports_command; lint_imports_command()',
            str(ROOT / 'pyproject.toml'),
            '--contract',
            contract,
            '--no-cache',
            '--no-logo',
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert '0 kept, 1 broken' in result.stdout
    return result.stdout


@pytest.mark.parametrize(
    ('contract', 'chain'),
    [
        ('controller-isolation', ('backend', 'qarness_protocol', 'qarness_exec.engine')),
        ('daemon-isolation', ('qarness_daemon', 'backend.database.model')),
        ('protocol-isolation', ('qarness_protocol', 'qarness_daemon.startup')),
        ('workspace-package-names', ('backend', 'qarness_release.signature')),
    ],
    ids=[
        'indirect-through-protocol',
        'controller-db-model',
        'shared-protocol-back-reference',
        'retired-release-package',
    ],
)
def test_import_linter_rejects_boundary_violations(package_tree: Path, contract: str, chain: tuple[str, ...]) -> None:
    """Reject each forbidden chain with the production Import Linter configuration."""
    target = package_tree.joinpath(*chain[-1].split('.')).with_suffix('.py')
    if not target.parent.exists():
        target.parent.mkdir()
        (target.parent / '__init__.py').touch()
    target.touch()
    for importer, imported in itertools.pairwise(chain):
        (package_tree / importer / '__init__.py').write_text(f'import {imported}\n')

    output = _lint_rejected_imports(package_tree, contract)
    for importer, imported in itertools.pairwise(chain):
        # External packages appear as top-level nodes in Import Linter's graph.
        expected = imported.partition('.')[0] if contract == 'workspace-package-names' else imported
        assert f'{importer} -> {expected}' in output


@pytest.mark.parametrize(
    ('directory', 'module', 'name'),
    [
        ('daemon', 'qarness_exec.engine', 'Engine'),
        ('protocol', 'qarness_protocol.anchors', 'TrustAnchors'),
    ],
)
def test_import_linter_rejects_workspace_directory_names(
    package_tree: Path, directory: str, module: str, name: str
) -> None:
    """Reject the source-directory spelling even when it resolves from the repository root."""
    target = package_tree.joinpath(directory, *module.split('.')).with_suffix('.py')
    target.parent.mkdir(parents=True)
    target.write_text(f'class {name}: pass\n')
    (package_tree / 'backend/__init__.py').write_text(f'from {directory}.{module} import {name}\n')

    output = _lint_rejected_imports(package_tree, 'workspace-package-names')

    assert re.search(rf'\bbackend -> {re.escape(directory)}\b', output), output


@pytest.mark.parametrize(
    'entrypoint',
    [
        'backend/scripts/check_baseline_revision.py',
        'backend/scripts/migrate_local.py',
        'backend/alembic/env.py',
        'backend/alembic/versions/0001_baseline.py',
    ],
)
def test_import_linter_checks_controller_entrypoints(package_tree: Path, entrypoint: str) -> None:
    """Reject a runner import placed alongside the real script or Alembic entry point."""
    path = Path(entrypoint)
    target = package_tree / path
    target.parent.mkdir(parents=True, exist_ok=True)
    # Retain the repository's package layout so missing package markers cannot pass this test.
    for directory in path.parents:
        marker = directory / '__init__.py'
        if (ROOT / marker).is_file():
            (package_tree / marker).touch()
    target.write_text((ROOT / path).read_text() + '\nfrom qarness_exec.engine import Engine\n')
    (package_tree / 'qarness_exec/engine.py').touch()

    output = _lint_rejected_imports(package_tree, 'controller-isolation')

    module = '.'.join(path.with_suffix('').parts)
    assert f'{module} -> qarness_exec.engine' in output
