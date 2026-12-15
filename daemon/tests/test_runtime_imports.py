import ast
import sys
import tomllib

from importlib.metadata import packages_distributions
from pathlib import Path

import pytest

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from daemon.tests.imports import absolute_imports

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('member', ['daemon', 'protocol'])
def test_wheel_packages_import_only_declared_dependencies(member: str) -> None:
    """Require each member to declare the dependencies imported by its wheel."""
    root = ROOT / member
    with (root / 'pyproject.toml').open('rb') as config:
        project = tomllib.load(config)
    package_paths: list[str] = project['tool']['hatch']['build']['targets']['wheel']['packages']
    requirements: list[str] = project['project']['dependencies']
    dependencies = {canonicalize_name(Requirement(spec).name) for spec in requirements}
    package_dirs = [root / path for path in package_paths]
    allowed = sys.stdlib_module_names | {path.name for path in package_dirs}
    # A declared distribution can provide an import name that differs from its project name.
    allowed |= {
        module
        for module, distributions in packages_distributions().items()
        if any(canonicalize_name(name) in dependencies for name in distributions)
    }

    violations: list[str] = []
    for package in package_dirs:
        for path in sorted(package.rglob('*.py')):
            relative = path.relative_to(root)
            tree = ast.parse(path.read_bytes(), filename=str(relative))
            for module, lineno in absolute_imports(tree):
                top_level = module.partition('.')[0]
                if top_level not in allowed and canonicalize_name(top_level) not in dependencies:
                    violations.append(f'{relative}:{lineno}: undeclared runtime import {module}')

    assert not violations, '\n'.join(violations)
