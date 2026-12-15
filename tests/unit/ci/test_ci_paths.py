import os
import subprocess
import sys

from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / '.github/scripts/ci_paths.py'
pytestmark = pytest.mark.unit


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Create a repository with one commit for testing Git comparisons."""
    _git(tmp_path, 'init', '--quiet')
    _git(tmp_path, 'config', 'user.name', 'CI test')
    _git(tmp_path, 'config', 'user.email', 'ci@example.invalid')
    _git(tmp_path, 'commit', '--quiet', '--allow-empty', '-m', 'Initial commit')
    return tmp_path


def _select(repo: Path, event: str, before: str = '') -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            'GITHUB_EVENT_NAME': event,
            'GITHUB_SHA': _git(repo, 'rev-parse', 'HEAD'),
            'PUSH_BEFORE': before,
            'GITHUB_OUTPUT': str(repo / 'output'),
            'GITHUB_STEP_SUMMARY': str(repo / 'summary'),
        },
    )


@pytest.mark.parametrize(
    ['path', 'enabled'],
    [
        ('frontend/a.ts', {'controller'}),
        ('workers/a', {'daemon', 'r5'}),
        ('protocol/a.py', {'common', 'controller', 'daemon'}),
        ('tools/author_mcp/a.py', {'author_mcp'}),
        ('backend/alembic/versions/x.py', {'controller'}),
        ('deploy/seaweedfs-loopback.json', {'controller'}),
        ('.python-version', {'common', 'controller', 'daemon'}),
        ('.dockerignore', {'common', 'controller', 'daemon'}),
        ('.github/workflows/ci.yml', {'common', 'controller', 'daemon'}),
        ('docs/x.md', set()),
    ],
)
def test_selects_ci_for_push(repo: Path, path: str, enabled: set[str]) -> None:
    """Select all applicable jobs across the full push, even after an empty tip commit."""
    before = _git(repo, 'rev-parse', 'HEAD')
    changed = repo / path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.touch()
    _git(repo, 'add', path)
    _git(repo, 'commit', '-qm', 'Change path')
    _git(repo, 'commit', '-qm', 'Empty tip', '--allow-empty')

    result = _select(repo, 'push', before)

    assert result.returncode == 0, result.stdout
    outputs = dict(line.split('=', 1) for line in (repo / 'output').read_text().splitlines())
    assert set(outputs) == {'common', 'controller', 'daemon', 'r5', 'author_mcp'}
    assert {key for key, value in outputs.items() if value == 'true'} == enabled


def test_manual_compares_first_parent_and_includes_renamed_and_deleted_paths(repo: Path) -> None:
    """A cross-scope move and legacy removal both select work from the first-parent diff."""
    (repo / 'backend').mkdir()
    (repo / 'backend/a.py').write_text('print(1)\n')
    (repo / 'deploy/daemon/legacy').mkdir(parents=True)
    (repo / 'deploy/daemon/legacy/ci.yml').touch()
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'Add sources')
    _git(repo, 'switch', '-c', 'change')
    (repo / 'protocol').mkdir()
    _git(repo, 'mv', 'backend/a.py', 'protocol/a.py')
    _git(repo, 'rm', 'deploy/daemon/legacy/ci.yml')
    _git(repo, 'commit', '-qm', 'Move and remove sources')
    _git(repo, 'switch', '-')
    _git(repo, 'merge', '--no-ff', '--no-edit', 'change')

    result = _select(repo, 'workflow_dispatch')

    assert result.returncode == 0, result.stdout
    assert 'Compared paths: 3.' in (repo / 'summary').read_text()
    assert 'r5=true' in (repo / 'output').read_text()


@pytest.mark.parametrize(['event', 'before'], [('push', '0' * 40), ('push', 'a' * 40), ('workflow_dispatch', '')])
def test_missing_comparison_fails(repo: Path, event: str, before: str) -> None:
    """Reject push events without a usable base and manual runs with no first parent."""
    result = _select(repo, event, before)

    assert result.returncode == 1
    assert 'path selection failed' in (repo / 'summary').read_text()
    assert not (repo / 'output').exists()


def test_shallow_history_fails(repo: Path, tmp_path: Path) -> None:
    """Reject shallow history even when both supplied endpoints happen to be present."""
    clone = tmp_path / 'shallow'
    _git(repo, 'clone', '--depth', '1', repo.as_uri(), str(clone))
    result = _select(clone, 'push', _git(clone, 'rev-parse', 'HEAD'))

    assert result.returncode == 1
    assert 'complete Git history is required' in (clone / 'summary').read_text()
