import ast
import sys
import tomllib

from importlib.metadata import packages_distributions
from pathlib import Path
from typing import get_type_hints

import pytest

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from deploy.daemon.boundary import SHARED_DEPENDENCIES, absolute_imports
from qarness_exec.engine import Engine

ROOT = Path(__file__).resolve().parents[2]
# Database modules and standard-library server modules, including those in client packages.
SHARED_STDLIB_EXCLUSIONS = frozenset({
    '_dbm',
    '_gdbm',
    '_sqlite3',
    'dbm',
    'http.server',
    'shelve',
    'socketserver',
    'sqlite3',
    'wsgiref',
    'xmlrpc.server',
})

pytestmark = pytest.mark.unit


def _forbidden_imports(
    source: bytes | str, allowed: frozenset[str], *, excluded: frozenset[str] = frozenset()
) -> list[tuple[str, int]]:
    return [
        (module, lineno)
        for module, lineno in absolute_imports(ast.parse(source))
        if module.partition('.')[0] not in allowed
        or any(module == prefix or module.startswith(prefix + '.') for prefix in excluded)
    ]


def _dependency_policy(member: str, dependencies: frozenset[str]) -> tuple[frozenset[str], frozenset[str]]:
    if member == 'protocol':
        return sys.stdlib_module_names | frozenset(
            name.replace('-', '_') for name in dependencies & SHARED_DEPENDENCIES
        ), SHARED_STDLIB_EXCLUSIONS

    # A declared distribution can provide an import name that differs from its project name.
    distribution_modules = {
        module
        for module, distributions in packages_distributions().items()
        if any(canonicalize_name(name) in dependencies for name in distributions)
    }
    allowed = sys.stdlib_module_names | {name.replace('-', '_') for name in dependencies} | distribution_modules
    return allowed, frozenset()


@pytest.mark.parametrize('member', ['daemon', 'protocol'])
def test_wheel_packages_import_only_declared_dependencies(member: str) -> None:
    """Keep wheel imports within declared dependencies and enforce the shared package allowlist."""
    root = ROOT / member
    with (root / 'pyproject.toml').open('rb') as config:
        project = tomllib.load(config)
    package_paths: list[str] = project['tool']['hatch']['build']['targets']['wheel']['packages']
    requirements: list[str] = project['project']['dependencies']
    dependencies = frozenset(canonicalize_name(Requirement(spec).name) for spec in requirements)
    package_dirs = [root / path for path in package_paths]
    allowed, excluded = _dependency_policy(member, dependencies)
    allowed |= {path.name for path in package_dirs}
    violations = [
        f'{path.relative_to(root)}:{lineno}: disallowed runtime import {module}'
        for package in package_dirs
        for path in sorted(package.rglob('*.py'))
        for module, lineno in _forbidden_imports(path.read_bytes(), allowed, excluded=excluded)
    ]
    assert not violations, '\n'.join(violations)


def test_shared_import_allowlist_rejects_frameworks_and_stdlib_servers() -> None:
    """Reject DB and web dependencies while accepting shared dependencies and ordinary stdlib imports."""
    source = """
import sqlakeyset
from fastapi_pagination import Page
import starlette_context
import sqlite3
from http import server
import socketserver
from xmlrpc import server as xmlrpc_server
from http import client
from collections.abc import Mapping
from cryptography.exceptions import InvalidSignature
import rfc8785
from jsonschema import Draft202012Validator
import rfc3339_validator
import rfc3986_validator
"""
    allowed, excluded = _dependency_policy(
        'protocol',
        frozenset({
            'cryptography',
            'jsonschema',
            'rfc3339-validator',
            'rfc3986-validator',
            'rfc8785',
            'sqlakeyset',
            'fastapi-pagination',
        }),
    )
    assert [module for module, _ in _forbidden_imports(source, allowed, excluded=excluded)] == [
        'sqlakeyset',
        'fastapi_pagination.Page',
        'starlette_context',
        'sqlite3',
        'http.server',
        'socketserver',
        'xmlrpc.server',
    ]


def test_engine_annotations_resolve_at_runtime() -> None:
    """Resolve built-in types even in methods on the class that defines Engine.object."""
    assert get_type_hints(Engine.request)['body'] == dict[str, object] | None
    assert get_type_hints(Engine.object)['return'] == dict[str, object]
