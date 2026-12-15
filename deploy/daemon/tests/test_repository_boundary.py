import subprocess

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from deploy.daemon.boundary import check, inspect_workflow, python_violations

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


def test_reusable_ci_blocks_external_triggers_and_write_permission(tmp_path: Path) -> None:
    """Require a read-only caller and a reusable entry point."""
    workflow = tmp_path / 'daemon-ci.yml'
    workflow.write_text("""
on: [workflow_call, push]
permissions: {contents: read, packages: write}
jobs:
  smoke-amd64:
    secrets: inherit
""")
    _assert_violations(
        inspect_workflow(tmp_path, workflow),
        'daemon-ci.yml',
        'verification must grant only',
        'workflow_call-only',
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
    assert 'dynamic imports are forbidden' in next(python_violations('daemon/qarness_daemon/example.py', source))


def test_development_tools_cannot_import_controller() -> None:
    """Keep deploy tooling independent of controller code."""
    _assert_violations(
        python_violations('deploy/daemon/example.py', b'from backend import database'),
        'deploy/daemon/example.py',
        'forbidden development-tool import backend.database',
    )


def test_declared_protocol_dependencies_and_submodules_are_checked(tmp_path: Path) -> None:
    """Reject an unused, unapproved dependency and a submodule declaration."""
    protocol = tmp_path / 'protocol'
    protocol.mkdir()
    (protocol / 'pyproject.toml').write_text("""
[project]
dependencies = ["cryptography==51.0.1", "fastapi; sys_platform == 'linux'"]
[tool.uv.sources]
fastapi = { path = "../../external" }
""")
    (tmp_path / '.gitmodules').touch()
    subprocess.run(['git', 'init', '--quiet'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)

    violations = list(check(tmp_path))
    _assert_violations(violations, '.gitmodules', 'Git submodules are forbidden')
    _assert_violations(violations, 'protocol/pyproject.toml', 'declared dependency points outside', 'fastapi')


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
        ('ci.yml', ['paths', 'outputs', 'r5'], 'path output r5'),
        ('daemon-ci.yml', ['smoke-arm64'], 'smoke platform linux/arm64'),
        ('daemon-ci.yml', ['socket-rootless'], 'required job socket-rootless'),
    ],
)
def test_workflow_cannot_drop_required_coverage(tmp_path: Path, workflow_name: str, keys: list[str], kind: str) -> None:
    """Reject removal of a path output, a platform, or the rootless job from the real workflows."""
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


@pytest.mark.parametrize('job', ['smoke-amd64', 'smoke-arm64'])
def test_reusable_ci_cannot_drop_smoke_path_condition(tmp_path: Path, job: str) -> None:
    """Reject removal of only the path condition from either platform's job."""
    workflow = tmp_path / 'daemon-ci.yml'
    document = yaml.load((WORKFLOWS / workflow.name).read_text(), Loader=yaml.BaseLoader)
    del document['jobs'][job]['if']
    workflow.write_text(yaml.safe_dump(document))

    violations = list(inspect_workflow(tmp_path, workflow))
    _assert_violations(violations, workflow.name, f'{job} must use its R5 path condition')
    assert len(violations) == 1


@pytest.mark.parametrize('workflow_name', ['ci.yml', 'daemon-ci.yml'])
@pytest.mark.parametrize('level', ['job', 'step'])
def test_required_result_cannot_ignore_failures(tmp_path: Path, workflow_name: str, level: str) -> None:
    """Protect the required aggregate job and its steps from masked failures."""
    workflow = tmp_path / workflow_name
    document = yaml.load((WORKFLOWS / workflow_name).read_text(), Loader=yaml.BaseLoader)
    result = document['jobs']['result']
    target = result if level == 'job' else result['steps'][-1]
    target['continue-on-error'] = True
    workflow.write_text(yaml.safe_dump(document))

    _assert_violations(inspect_workflow(tmp_path, workflow), workflow_name, 'result and its steps')
