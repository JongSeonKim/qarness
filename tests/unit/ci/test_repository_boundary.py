import subprocess

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from tools.check_repository_boundaries import check, inspect_workflow, python_violations

if TYPE_CHECKING:
    from collections.abc import Iterable

pytestmark = pytest.mark.unit
WORKFLOWS = Path(__file__).resolve().parents[3] / '.github/workflows'


def _assert_violations(violations: Iterable[str], filename: str, *kinds: str) -> None:
    relevant = [violation for violation in violations if violation.startswith(filename + ':')]
    for kind in kinds:
        assert any(kind in violation for violation in relevant), relevant


def test_workflow_blocks_unpinned_checkout_and_external_dependencies(tmp_path: Path) -> None:
    """Reject unpinned actions, other repositories, submodules and paths that escape the checkout."""
    workflow = tmp_path / 'example.yml'
    workflow.write_text("""
on: workflow_dispatch
jobs:
  check:
    steps:
      - uses: actions/checkout@v7
        with:
          repository: other/project
          submodules: recursive
      - uses: ./../outside-action
      - working-directory: ../other
        run: check
""")
    _assert_violations(
        inspect_workflow(tmp_path, workflow),
        'example.yml',
        'uses must be pinned',
        'must target this repository',
        'checkout of submodules',
        'local uses points outside',
        'workflow path points outside',
    )


def test_ci_blocks_unapproved_triggers_and_write_permission(tmp_path: Path) -> None:
    """Require read-only access and approved CI triggers."""
    workflow = tmp_path / 'ci.yml'
    workflow.write_text("""
on: [pull_request, push]
permissions: {contents: read, packages: write}
jobs:
  controller-image:
    secrets: inherit
""")
    _assert_violations(
        inspect_workflow(tmp_path, workflow),
        'ci.yml',
        'verification must grant only',
        'CI must use the approved main, pull request, merge queue and manual triggers',
        'no passed secrets',
    )


@pytest.mark.parametrize(
    'source',
    [
        b"__import__('backend')",
        b"import importlib as il\nil.import_module('backend')",
        b'from importlib import import_module as load',
    ],
)
def test_product_dynamic_imports_are_rejected(source: bytes) -> None:
    """Keep product imports visible to Import Linter, including the common aliased forms."""
    assert 'dynamic imports are forbidden' in next(python_violations('backend/example.py', source))


def test_development_tools_cannot_import_controller() -> None:
    """Keep deploy tooling independent of controller code."""
    _assert_violations(
        python_violations('tools/example.py', b'from backend import database'),
        'tools/example.py',
        'forbidden development-tool import backend.database',
    )


def test_declared_external_dependencies_and_submodules_are_checked(tmp_path: Path) -> None:
    """Reject a dependency outside the checkout and a submodule declaration."""
    (tmp_path / 'pyproject.toml').write_text("""
[tool.uv.sources]
external = { path = "../external" }
""")
    (tmp_path / '.gitmodules').touch()
    subprocess.run(['git', 'init', '--quiet'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)

    violations = list(check(tmp_path))
    _assert_violations(violations, '.gitmodules', 'Git submodules are forbidden')
    _assert_violations(violations, 'pyproject.toml', 'declared dependency points outside')


def test_other_objects_may_use_import_module_method() -> None:
    """Permit unrelated methods with the same name as importlib's loader."""
    assert not list(python_violations('backend/example.py', b'obj.import_module()'))


@pytest.mark.parametrize(
    ['command', 'kind'],
    [
        ('docker build ../shared', 'external Docker build input'),
        ('docker build "${{ github.workspace }}/../shared"', 'external Docker build input'),
        ('docker build "$GITHUB_WORKSPACE/../shared"', 'external Docker build input'),
        ('docker build -f "${GITHUB_WORKSPACE}/../Dockerfile" .', 'external Docker build input'),
        ('docker buildx build --build-context shared="$GITHUB_WORKSPACE/../shared" .', 'external Docker build input'),
        ('docker buildx build --file=/tmp/Dockerfile .', 'external Docker build input'),
        ('git clone https://github.com/example/other', 'external Git source'),
        ('git fetch https://github.com/example/other', 'external Git source'),
        ('git checkout https://github.com/example/other', 'external Git source'),
        ('git -C /tmp/other checkout main', 'external Git source'),
    ],
)
def test_workflow_shell_cannot_use_external_build_sources(tmp_path: Path, command: str, kind: str) -> None:
    """Check shell bodies for literal commands that depend on source outside the checkout."""
    workflow = tmp_path / 'publish.yml'
    workflow.write_text(yaml.safe_dump({'on': 'workflow_dispatch', 'jobs': {'example': {'steps': [{'run': command}]}}}))
    _assert_violations(inspect_workflow(tmp_path, workflow), workflow.name, kind)


def test_new_workflow_cannot_trigger_on_pull_request(tmp_path: Path) -> None:
    """Reserve additional workflows for manual dispatch."""
    workflow = tmp_path / 'publish.yml'
    workflow.write_text('on: [workflow_dispatch, pull_request]\njobs: {}\n')
    _assert_violations(inspect_workflow(tmp_path, workflow), workflow.name, 'workflow_dispatch only')


@pytest.mark.parametrize(
    ['workflow_name', 'keys', 'kind'],
    [
        ('ci.yml', ['paths', 'outputs', 'controller'], 'path output controller'),
        ('ci.yml', ['controller-tests'], 'required job controller-tests'),
        ('ci.yml', ['author-mcp-wheel'], 'required job author-mcp-wheel'),
    ],
)
def test_workflow_cannot_drop_required_coverage(tmp_path: Path, workflow_name: str, keys: list[str], kind: str) -> None:
    """Reject removal of a required path output or verification job from CI."""
    workflow = tmp_path / workflow_name
    document = yaml.load((WORKFLOWS / workflow_name).read_text(), Loader=yaml.BaseLoader)
    parent = document['jobs']
    for key in keys[:-1]:
        parent = parent[key]
    del parent[keys[-1]]
    workflow.write_text(yaml.safe_dump(document))
    _assert_violations(inspect_workflow(tmp_path, workflow), workflow_name, kind)


@pytest.mark.parametrize(
    'command',
    [
        'docker build --build-arg API_URL=https://example.com .',
        'docker build --build-arg PREFIX=/opt/app .',
        'docker build --build-arg=PREFIX=../container-path --file "${{ github.workspace }}/deploy/Dockerfile" .',
        'docker buildx build --build-context=shared=$GITHUB_WORKSPACE/deploy "$GITHUB_WORKSPACE"',
    ],
)
def test_workflow_accepts_build_arguments_and_in_repo_sources(tmp_path: Path, command: str) -> None:
    """Treat build variables as values and resolve workspace paths within the checkout."""
    workflow = tmp_path / 'publish.yml'
    workflow.write_text(yaml.safe_dump({'on': 'workflow_dispatch', 'jobs': {'example': {'steps': [{'run': command}]}}}))
    assert not list(inspect_workflow(tmp_path, workflow))


@pytest.mark.parametrize('level', ['job', 'step'])
def test_required_result_cannot_ignore_failures(tmp_path: Path, level: str) -> None:
    """Protect the required aggregate job and its steps from masked failures."""
    workflow = tmp_path / 'ci.yml'
    document = yaml.load((WORKFLOWS / workflow.name).read_text(), Loader=yaml.BaseLoader)
    result = document['jobs']['result']
    target = result if level == 'job' else result['steps'][-1]
    target['continue-on-error'] = True
    workflow.write_text(yaml.safe_dump(document))

    _assert_violations(inspect_workflow(tmp_path, workflow), workflow.name, 'result and its steps')


def test_author_wheel_is_independent_of_controller_code() -> None:
    """Apply the standalone package boundary even to a type-checking import."""
    source = b'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from backend.app.user import service\n'
    (violation,) = python_violations('tools/author_mcp/qarness_author_mcp/client.py', source)
    assert 'forbidden author package import backend.app.user.service' in violation


@pytest.mark.parametrize(
    'path',
    ['tools/mock_daemon/qarness_mock_daemon/client.py', 'tools/mock_daemon/tests/test_client.py'],
)
def test_mock_daemon_is_independent_of_controller_code(path: str) -> None:
    """Keep the mock daemon and its tests from importing the controller."""
    source = b'from backend.app.user import service\n'
    (violation,) = python_violations(path, source)
    assert 'forbidden mock daemon import backend.app.user.service' in violation


def test_backend_does_not_identify_the_mock_daemon() -> None:
    """Keep mock recognition out of server code and strings."""
    root = Path(__file__).resolve().parents[3]
    markers = ('mock', '모의', 'qarness-mock-daemon')
    for path in sorted((root / 'backend/app').rglob('*.py')):
        lowered = path.read_text(encoding='utf-8').lower()
        assert not any(marker.lower() in lowered for marker in markers), path


def test_mock_daemon_is_not_in_deploy_or_release_sources() -> None:
    """Keep the development mock out of the controller image and release jobs."""
    root = Path(__file__).resolve().parents[3]
    candidates = [
        *(p for p in (root / 'deploy').rglob('*') if p.is_file() and '__pycache__' not in p.parts),
        *(p for p in (root / '.github/workflows').rglob('*.yml')),
    ]
    for path in candidates:
        lowered = path.read_text(encoding='utf-8', errors='ignore').lower()
        assert not any(marker in lowered for marker in ('mock_daemon', 'qarness-mock-daemon', 'qarness_mock_daemon')), (
            path
        )
