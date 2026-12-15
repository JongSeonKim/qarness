import subprocess

from typing import TYPE_CHECKING

import pytest

from deploy.daemon.boundary import check, inspect_workflow, python_violations

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def test_workflow_blocks_unpinned_checkout_and_external_dependencies(tmp_path: Path) -> None:
    """Reject unpinned actions, other repositories, submodules and paths that escape the checkout."""
    workflow = tmp_path / 'example.yml'
    workflow.write_text("""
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
    assert list(inspect_workflow(tmp_path, workflow)) == [
        'example.yml: uses must be pinned to a full SHA or Docker digest: actions/checkout@v7',
        'example.yml: actions/checkout must target this repository',
        'example.yml: checkout of submodules is forbidden',
        'example.yml: local uses points outside the repository: ./../outside-action',
        'example.yml: workflow path points outside the repository: ../other',
    ]


def test_reusable_ci_blocks_external_triggers_write_permission_and_ungated_smoke(tmp_path: Path) -> None:
    """Require a read-only caller, a reusable entry point and the R5 condition."""
    workflow = tmp_path / 'daemon-ci.yml'
    workflow.write_text("""
on: [workflow_call, push]
permissions: {contents: read, packages: write}
jobs:
  smoke:
    secrets: inherit
""")
    assert list(inspect_workflow(tmp_path, workflow)) == [
        'daemon-ci.yml: verification must grant only contents: read',
        'daemon-ci.yml: daemon CI must be workflow_call-only',
        'daemon-ci.yml: R5 must use its path condition',
        'daemon-ci.yml: smoke must use read-only contents and no passed secrets',
    ]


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
    assert list(python_violations('deploy/daemon/example.py', b'from backend import database')) == [
        'deploy/daemon/example.py:1: forbidden development-tool import backend.database',
    ]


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

    assert list(check(tmp_path)) == [
        '.gitmodules: Git submodules are forbidden',
        'protocol/pyproject.toml: declared dependency points outside the repository',
        'protocol/pyproject.toml: unapproved runtime dependencies: fastapi',
    ]
