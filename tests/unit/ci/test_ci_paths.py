import os
import shutil
import subprocess
import sys

from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / '.github/scripts/ci_paths.py'
pytestmark = pytest.mark.unit


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    """Create a repository with one commit for testing Git comparisons."""
    _git(tmp_path, 'init', '--quiet', '--initial-branch=main')
    _git(tmp_path, 'config', 'user.name', 'CI test')
    _git(tmp_path, 'config', 'user.email', 'ci@example.invalid')
    _git(tmp_path, 'commit', '--quiet', '--allow-empty', '-m', 'Initial commit')
    return tmp_path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Give each Git comparison a fresh repository."""
    return _init_repo(tmp_path)


@pytest.fixture(scope='module')
def initial_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Provide a read-only template for the unclassified path cases."""
    return _init_repo(tmp_path_factory.mktemp('initial-repo'))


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
        'CI_BASE_SHA': before,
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
        ('frontend/index.html', {'controller_checks', 'controller_image'}),
        ('tools/author_mcp/a.py', {'author_mcp'}),
        ('backend/main.py', {'controller', 'controller_checks', 'controller_image', 'author_mcp'}),
        ('backend/alembic/versions/x.py', {'controller', 'controller_checks', 'controller_image', 'author_mcp'}),
        ('deploy/seaweedfs-loopback.json', {'controller', 'author_mcp'}),
        ('deploy/compose.ci.yml', {'controller', 'author_mcp'}),
        ('deploy/preview.py', {'controller_checks'}),
        ('deploy/preview.toml', {'controller_checks'}),
        ('deploy/preview-data.json', {'controller_checks'}),
        ('deploy/supabase-root-2021-ca.crt', {'controller_checks'}),
        ('.python-version', {'common', 'controller', 'controller_checks', 'controller_image', 'author_mcp'}),
        ('.dockerignore', {'common', 'controller', 'controller_checks', 'controller_image', 'author_mcp'}),
        ('.github/workflows/ci.yml', {'common', 'controller', 'controller_checks', 'controller_image', 'author_mcp'}),
        ('README.md', {'controller_image'}),
        ('AGENTS.md', set()),
        ('tests/conftest.py', {'controller', 'controller_checks', 'author_mcp'}),
    ],
)
def test_selects_ci_for_pull_request(repo: Path, path: str, enabled: set[str]) -> None:
    """Select applicable jobs across the full pull request, even after an empty tip commit."""
    before = _git(repo, 'rev-parse', 'HEAD')
    changed = repo / path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.touch()
    _git(repo, 'add', path)
    _git(repo, 'commit', '-qm', 'Change path')
    _git(repo, 'commit', '-qm', 'Empty tip', '--allow-empty')

    result = _select(repo, 'pull_request', before)

    assert result.returncode == 0, result.stdout
    outputs = dict(line.split('=', 1) for line in (repo / 'output').read_text().splitlines())
    assert set(outputs) == {'common', 'controller', 'controller_checks', 'controller_image', 'author_mcp'}
    assert {key for key, value in outputs.items() if value == 'true'} == enabled


@pytest.mark.parametrize(
    'unknown',
    [
        'ty.toml',
        'pytest.ini',
        'conftest.py',
        'ruff.toml',
        '.editorconfig',
        '.gitignore',
        'docs/api/openapi.yaml',
        'contracts/contract.yaml',
        'config/new.yml',
        'docs/notes.md',
    ],
)
@pytest.mark.parametrize('mixed', [False, True], ids=['unknown-only', 'mixed-with-known'])
def test_unclassified_pr_paths_require_full_ci(
    initial_repo: Path, tmp_path: Path, unknown: str, *, mixed: bool
) -> None:
    """Any unclassified path enables all jobs, including alongside a classified path."""
    repo = shutil.copytree(initial_repo, tmp_path / 'repo')
    base = _git(repo, 'rev-parse', 'HEAD')
    for name in [unknown, 'frontend/index.html'] if mixed else [unknown]:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        _git(repo, 'add', name)
    _git(repo, 'commit', '-qm', 'Change paths')

    result = _select(repo, 'pull_request', base)

    assert result.returncode == 0, result.stdout
    outputs = dict(line.split('=', 1) for line in (repo / 'output').read_text().splitlines())
    assert outputs == dict.fromkeys(
        ('common', 'controller', 'controller_checks', 'controller_image', 'author_mcp'), 'true'
    )


@pytest.mark.parametrize('event', ['push', 'merge_group', 'workflow_dispatch'])
def test_non_pr_run_selects_every_job_for_docs_only_changes(repo: Path, event: str) -> None:
    """Main and the queue run all jobs even for a docs-only diff."""
    base = _git(repo, 'rev-parse', 'HEAD')
    (repo / 'AGENTS.md').touch()
    _git(repo, 'add', 'AGENTS.md')
    _git(repo, 'commit', '-qm', 'Docs only')
    result = _select(repo, event, base, ref='refs/heads/main')
    assert result.returncode == 0, result.stdout
    outputs = dict(line.split('=', 1) for line in (repo / 'output').read_text().splitlines())
    assert outputs == dict.fromkeys(
        ('common', 'controller', 'controller_checks', 'controller_image', 'author_mcp'), 'true'
    )


@pytest.mark.parametrize('ref', ['refs/heads/main', None], ids=['full-ref', 'name-only'])
def test_manual_on_main_compares_first_parent_and_includes_renamed_and_deleted_paths(
    repo: Path, ref: str | None
) -> None:
    """A manual run on main uses the first-parent diff, including moves and removals."""
    (repo / 'backend').mkdir()
    (repo / 'backend/a.py').write_text('print(1)\n')
    (repo / 'docs').mkdir(parents=True)
    (repo / 'docs/obsolete.md').touch()
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'Add sources')
    first_parent = _git(repo, 'rev-parse', 'HEAD')
    _git(repo, 'switch', '-c', 'change')
    _git(repo, 'mv', 'backend/a.py', 'docs/a.py')
    _git(repo, 'rm', 'docs/obsolete.md')
    _git(repo, 'commit', '-qm', 'Move and remove sources')
    _git(repo, 'switch', '-')
    _git(repo, 'merge', '--no-ff', '--no-edit', 'change')

    result = _select(repo, 'workflow_dispatch', ref=ref, ref_name='main')

    assert result.returncode == 0, result.stdout
    summary = (repo / 'summary').read_text()
    assert f'Base: `{first_parent}`.' in summary
    assert 'Compared paths: 3.' in summary
    assert 'controller=true' in (repo / 'output').read_text()


@pytest.mark.parametrize('ref', ['refs/heads/change', None], ids=['full-ref', 'name-only'])
def test_manual_on_non_main_branch_fails(repo: Path, ref: str | None) -> None:
    """Reject a manual run on a topic branch even when it shares history with main."""
    _git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _git(repo, 'switch', '-c', 'change')
    _git(repo, 'commit', '-qm', 'Branch tip', '--allow-empty')

    result = _select(repo, 'workflow_dispatch', ref=ref, ref_name='change')

    assert result.returncode == 1
    assert 'workflow_dispatch is allowed only on main' in (repo / 'summary').read_text()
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
