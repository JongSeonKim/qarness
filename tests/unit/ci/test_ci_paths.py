import os
import subprocess
import sys

from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[3] / '.github/scripts/ci_paths.py'
pytestmark = pytest.mark.unit


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Create a repository with one commit for testing Git comparisons."""
    _git(tmp_path, 'init', '--quiet', '--initial-branch=main')
    _git(tmp_path, 'config', 'user.name', 'CI test')
    _git(tmp_path, 'config', 'user.email', 'ci@example.invalid')
    _git(tmp_path, 'commit', '--quiet', '--allow-empty', '-m', 'Initial commit')
    return tmp_path


def _select(
    repo: Path,
    event: str,
    before: str = '',
    *,
    ref: str | None = None,
    ref_name: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        'GITHUB_EVENT_NAME': event,
        'GITHUB_SHA': _git(repo, 'rev-parse', 'HEAD'),
        'PUSH_BEFORE': before,
        'GITHUB_OUTPUT': str(repo / 'output'),
        'GITHUB_STEP_SUMMARY': str(repo / 'summary'),
    }
    for key, value in (('GITHUB_REF', ref), ('GITHUB_REF_NAME', ref_name)):
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value

    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env=env,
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
    assert outputs.pop('base_sha') == before
    assert set(outputs) == {'common', 'controller', 'daemon', 'r5', 'author_mcp'}
    assert {key for key, value in outputs.items() if value == 'true'} == enabled


@pytest.mark.parametrize('ref', ['refs/heads/main', None], ids=['full-ref', 'name-only'])
def test_manual_on_main_compares_first_parent_and_includes_renamed_and_deleted_paths(
    repo: Path, ref: str | None
) -> None:
    """A manual run on main uses the first-parent diff, including moves and removals."""
    (repo / 'backend').mkdir()
    (repo / 'backend/a.py').write_text('print(1)\n')
    (repo / 'deploy/daemon').mkdir(parents=True)
    (repo / 'deploy/daemon/obsolete.yml').touch()
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'Add sources')
    first_parent = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'switch', '-c', 'change')
    (repo / 'protocol').mkdir()
    _git(repo, 'mv', 'backend/a.py', 'protocol/a.py')
    _git(repo, 'rm', 'deploy/daemon/obsolete.yml')
    _git(repo, 'commit', '-qm', 'Move and remove sources')
    _git(repo, 'switch', '-')
    _git(repo, 'merge', '--no-ff', '--no-edit', 'change')

    result = _select(repo, 'workflow_dispatch', ref=ref, ref_name='main')

    assert result.returncode == 0, result.stdout
    summary = (repo / 'summary').read_text()
    assert f'Base: `{first_parent}`.' in summary
    assert 'Compared paths: 3.' in summary
    assert 'r5=true' in (repo / 'output').read_text()


@pytest.mark.parametrize('ref', ['refs/heads/change', None], ids=['full-ref', 'name-only'])
def test_manual_on_branch_selects_r5_from_earlier_commit(repo: Path, ref: str | None) -> None:
    """Use the shared ancestor even when origin/main advances and the tip has no daemon changes."""
    base = _git(repo, 'rev-parse', 'HEAD')
    (repo / 'backend').mkdir()
    (repo / 'backend/main_only.py').touch()
    _git(repo, 'add', 'backend')
    _git(repo, 'commit', '-qm', 'Advance main')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(repo, 'switch', '-c', 'change', base)
    (repo / 'daemon').mkdir()
    (repo / 'daemon/a.py').touch()
    _git(repo, 'add', 'daemon')
    _git(repo, 'commit', '-qm', 'Change daemon')
    _git(repo, 'commit', '-qm', 'Empty tip', '--allow-empty')

    result = _select(repo, 'workflow_dispatch', ref=ref, ref_name='change')

    assert result.returncode == 0, result.stdout
    outputs = (repo / 'output').read_text().splitlines()
    assert f'base_sha={base}' in outputs
    assert 'r5=true' in outputs
    assert 'controller=false' in outputs
    assert f'Base: `{base}` (merge-base with `origin/main`).' in (repo / 'summary').read_text()


@pytest.mark.parametrize('has_origin_main', [False, True], ids=['missing-main', 'unrelated-main'])
def test_manual_on_branch_fails_without_merge_base(repo: Path, *, has_origin_main: bool) -> None:
    """Fail branch runs without a common ancestor while a first-parent diff remains available."""
    _git(repo, 'switch', '-c', 'change')
    _git(repo, 'commit', '-qm', 'Branch tip', '--allow-empty')
    if has_origin_main:
        _git(repo, 'switch', '--orphan', 'unrelated')
        _git(repo, 'commit', '-qm', 'Unrelated root', '--allow-empty')
        _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
        _git(repo, 'switch', 'change')

    result = _select(repo, 'workflow_dispatch', ref='refs/heads/change')

    assert result.returncode == 1
    assert 'could not find a merge-base with origin/main' in (repo / 'summary').read_text()
    assert not (repo / 'output').exists()


@pytest.mark.parametrize(
    ('ref', 'ref_name', 'error'),
    [
        pytest.param('refs/tags/main', 'main', 'requires a branch ref', id='tag'),
        pytest.param('refs/pull/26/merge', '26/merge', 'requires a branch ref', id='pull-ref'),
        pytest.param('refs/heads/', None, 'invalid branch ref', id='empty-branch'),
        pytest.param(None, None, 'requires GITHUB_REF or GITHUB_REF_NAME', id='missing-ref'),
    ],
)
def test_manual_rejects_unusable_branch_refs(repo: Path, ref: str | None, ref_name: str | None, error: str) -> None:
    """Reject unusable refs even when the target commit is in origin/main."""
    _git(repo, 'commit', '-qm', 'Main tip', '--allow-empty')
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')

    result = _select(repo, 'workflow_dispatch', ref=ref, ref_name=ref_name)

    assert result.returncode == 1
    assert error in (repo / 'summary').read_text()
    assert not (repo / 'output').exists()


@pytest.mark.parametrize(['event', 'before'], [('push', '0' * 40), ('push', 'a' * 40), ('workflow_dispatch', '')])
def test_missing_comparison_fails(repo: Path, event: str, before: str) -> None:
    """Reject push events without a usable base and manual runs with no first parent."""
    result = _select(repo, event, before, ref='refs/heads/main')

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


@pytest.mark.parametrize('path', ['backend/main.py', 'frontend/index.html', 'docs/runner-migration.md'])
def test_e01_copy_check_runs_without_daemon_changes(repo: Path, path: str) -> None:
    """Check E01 copies with the selected base when path selection disables daemon checks and R5."""
    before = _git(repo, 'rev-parse', 'HEAD')
    changed = repo / path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.touch()
    _git(repo, 'add', path)
    _git(repo, 'commit', '-qm', 'Change non-daemon path')

    result = _select(repo, 'push', before)
    assert result.returncode == 0, result.stdout
    outputs = dict(line.split('=', 1) for line in (repo / 'output').read_text().splitlines())
    assert outputs['base_sha'] == before
    assert outputs['daemon'] == outputs['r5'] == 'false'

    jobs = yaml.load((SCRIPT.parents[1] / 'workflows/ci.yml').read_bytes(), Loader=yaml.BaseLoader)['jobs']
    assert jobs['paths']['outputs']['base_sha'] == '${{ steps.paths.outputs.base_sha }}'
    boundaries = jobs['boundaries']
    assert boundaries['if'] == '${{ !cancelled() }}'
    assert boundaries['needs'] == 'paths'
    assert any(
        step.get('with', {}).get('fetch-depth') == '0'
        for step in boundaries['steps']
        if step.get('uses', '').startswith('actions/checkout@')
    )
    (check,) = [step for step in boundaries['steps'] if 'deploy/daemon/vault_blocks.py' in step.get('run', '')]
    assert 'if' not in check and 'continue-on-error' not in check
    assert check['env']['CI_BASE_SHA'] == '${{ needs.paths.outputs.base_sha }}'
    assert check['run'] == 'uv run --locked python deploy/daemon/vault_blocks.py --base-sha "$CI_BASE_SHA"'
