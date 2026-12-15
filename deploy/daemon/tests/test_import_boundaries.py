import itertools
import subprocess
import sys

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('contract', 'chain'),
    [
        ('controller-isolation', ('backend', 'qarness_release', 'qarness_exec.engine')),
        ('daemon-isolation', ('qarness_daemon', 'backend.database.model')),
        ('shared-release-isolation', ('qarness_release', 'qarness_daemon.startup')),
    ],
    ids=['indirect-through-release', 'controller-db-model', 'shared-release-back-reference'],
)
def test_import_linter_rejects_boundary_violations(tmp_path: Path, contract: str, chain: tuple[str, ...]) -> None:
    """Reject each forbidden chain with the production Import Linter configuration."""
    packages = ('backend', 'qarness_daemon', 'qarness_exec', 'qarness_release')
    for package in packages:
        folder = tmp_path / package
        folder.mkdir()
        (folder / '__init__.py').touch()

    target = tmp_path.joinpath(*chain[-1].split('.')).with_suffix('.py')
    if not target.parent.exists():
        target.parent.mkdir()
        (target.parent / '__init__.py').touch()
    target.touch()
    for importer, imported in itertools.pairwise(chain):
        (tmp_path / importer / '__init__.py').write_text(f'import {imported}\n')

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
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert '0 kept, 1 broken' in result.stdout
    for importer, imported in itertools.pairwise(chain):
        assert f'{importer} -> {imported}' in result.stdout
