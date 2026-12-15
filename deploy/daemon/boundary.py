"""Check repository boundaries that the Python import graph does not cover."""

import ast
import os
import re
import subprocess
import tomllib

from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

if TYPE_CHECKING:
    from collections.abc import Iterator


ROOT = Path(__file__).resolve().parents[2]
SHARED_DEPENDENCIES = frozenset({'cryptography', 'rfc8785'})
FORBIDDEN_TOOL_IMPORTS = {
    'backend',
    'app',
    'frontend',
    'qarness_web',
    'author_mcp',
    'qarness_mcp',
    'qarness_author_mcp',
}
PRODUCT = ('backend/', 'daemon/qarness_', 'protocol/qarness_', 'tools/author_mcp/qarness_author_mcp/')
SIBLING_PATH = re.compile(
    r'\.\./qarness(?:-web|-runner|-legacy)?/|qarness-web/(?:backend|frontend)/|tools/qarness_mcp/'  # boundary: allow
)
PINNED_ACTION = re.compile(r'[^@\s]+@[0-9a-fA-F]{40}')
PINNED_IMAGE = re.compile(r'docker://[^@\s]+@sha256:[0-9a-f]{64}')
THIS_REPO = re.compile(r'jongseonkim/qarness-web|\$\{\{\s*github\.repository\s*\}\}', re.IGNORECASE)


def absolute_imports(tree: ast.AST) -> Iterator[tuple[str, int]]:
    """Yield absolute import names and source line numbers."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                yield f'{node.module}.{alias.name}', node.lineno


def python_violations(path: str, source: bytes) -> Iterator[str]:
    tree = ast.parse(source, filename=path)
    if (
        path.startswith(('deploy/daemon/', '.github/scripts/', 'tools/'))
        and '/tests/' not in path
        and not path.startswith('tools/author_mcp/')
    ):
        for module, line in absolute_imports(tree):
            if module.partition('.')[0] in FORBIDDEN_TOOL_IMPORTS:
                yield f'{path}:{line}: forbidden development-tool import {module}'
    if path.startswith(PRODUCT):
        for module, line in absolute_imports(tree):
            if module in {'importlib.import_module', 'importlib.*', 'builtins.__import__', 'builtins.*'}:
                yield f'{path}:{line}: dynamic imports are forbidden in product code'
        for node in ast.walk(tree):
            if (isinstance(node, ast.Name) and node.id == '__import__') or (
                isinstance(node, ast.Attribute) and node.attr in {'import_module', '__import__'}
            ):
                yield f'{path}:{node.lineno}: dynamic imports are forbidden in product code'


def inside(root: Path, value: str) -> bool:
    return not Path(value).is_absolute() and (root / value).resolve().is_relative_to(root)


def _ci_conditions(jobs: dict[str, Any], relative: Path) -> Iterator[str]:
    for job in ('controller-checks', 'controller-tests', 'controller-image', 'daemon'):
        scope = job.partition('-')[0]
        if jobs.get(job, {}).get('if') != f"needs.paths.outputs.{scope} == 'true'":
            yield f'{relative}: {job} must use its path condition'
    if 'paths' not in jobs or jobs['paths'].get('if') or jobs['paths'].get('needs'):
        yield f'{relative}: path selection must run first and without conditions'
    for job in ('boundaries', 'secrets'):
        if jobs.get(job, {}).get('if') != '${{ !cancelled() }}' or jobs[job].get('needs') != 'paths':
            yield f'{relative}: {job} must run after path selection even if it failed'
    daemon = jobs.get('daemon', {})
    if daemon.get('uses') != './.github/workflows/daemon-ci.yml' or daemon.get('with', {}).get('r5') != (
        "${{ needs.paths.outputs.r5 == 'true' }}"
    ):
        yield f'{relative}: daemon CI must use the same revision and forward the R5 path decision'


def _verification_policy(workflow: dict[str, Any], relative: Path) -> Iterator[str]:
    readonly = {'contents': 'read'}
    if workflow.get('permissions') != readonly:
        yield f'{relative}: verification must grant only contents: read'
    events = workflow.get('on')
    jobs = workflow.get('jobs', {})
    if relative.name == 'ci.yml':
        if events != {'push': {'branches': ['main']}, 'workflow_dispatch': ''}:
            yield f'{relative}: CI must run only for main pushes and workflow_dispatch'
        yield from _ci_conditions(jobs, relative)
    else:
        if not isinstance(events, dict) or set(events) != {'workflow_call'}:
            yield f'{relative}: daemon CI must be workflow_call-only'
        if jobs.get('smoke', {}).get('if') != 'inputs.r5':
            yield f'{relative}: R5 must use its path condition'

    for name, job in jobs.items():
        if job.get('permissions', readonly) != readonly or 'secrets' in job:
            yield f'{relative}: {name} must use read-only contents and no passed secrets'


def _workflow_step(root: Path, relative: Path, fields: dict[str, Any]) -> Iterator[str]:
    reference = fields.get('uses', '')
    inputs = {key.lower(): value for key, value in fields.get('with', {}).items()}
    if reference.startswith('./'):
        if not inside(root, reference):
            yield f'{relative}: local uses points outside the repository: {reference}'
    elif reference and not (PINNED_IMAGE if reference.startswith('docker://') else PINNED_ACTION).fullmatch(reference):
        yield f'{relative}: uses must be pinned to a full SHA or Docker digest: {reference}'
    if reference.partition('@')[0].lower() == 'actions/checkout':
        if 'repository' in inputs and not THIS_REPO.fullmatch(inputs['repository']):
            yield f'{relative}: actions/checkout must target this repository'
        if inputs.get('submodules', 'false').lower() != 'false':
            yield f'{relative}: checkout of submodules is forbidden'
    paths = [fields.get('working-directory', ''), *(inputs.get(key, '') for key in ('path', 'context', 'file'))]
    for value in paths:
        if value and not inside(root, value):
            yield f'{relative}: workflow path points outside the repository: {value}'


def inspect_workflow(root: Path, path: Path) -> Iterator[str]:
    # BaseLoader preserves the literal 'on' key and normalizes scalar inputs to strings.
    workflow = yaml.load(path.read_bytes(), Loader=yaml.BaseLoader)
    relative = path.relative_to(root)
    if path.name in {'ci.yml', 'daemon-ci.yml'}:
        yield from _verification_policy(workflow, relative)
    for job in workflow.get('jobs', {}).values():
        for fields in [job, *job.get('steps', [])]:
            yield from _workflow_step(root, relative, fields)


def _project_violations(root: Path, path: Path) -> Iterator[str]:
    relative = path.relative_to(root)
    project = tomllib.loads(path.read_text())
    sources = project.get('tool', {}).get('uv', {}).get('sources', {})
    for source in sources.values():
        for item in source if isinstance(source, list) else [source]:
            if 'path' in item and not inside(root, str(relative.parent / item['path'])):
                yield f'{relative}: declared dependency points outside the repository'
    if relative == Path('protocol/pyproject.toml'):
        declared = {canonicalize_name(Requirement(spec).name) for spec in project['project']['dependencies']}
        if unexpected := declared - SHARED_DEPENDENCIES:
            yield f'{relative}: unapproved runtime dependencies: {", ".join(sorted(unexpected))}'


def _text_violations(relative: str, content: bytes) -> Iterator[str]:
    if relative.endswith('.py'):
        yield from python_violations(relative, content)
    if b'\0' not in content:
        for number, line in enumerate(content.decode(errors='surrogateescape').splitlines(), 1):
            if SIBLING_PATH.search(line) and 'boundary: allow' not in line:
                yield f'{relative}:{number}: forbidden sibling repository path'


def check(root: Path) -> Iterator[str]:
    """Check tracked sources, workflow settings, and the protocol dependency declaration."""
    index = subprocess.run(['git', 'ls-files', '--stage', '-z'], cwd=root, check=True, capture_output=True)
    workflows = root / '.github/workflows'
    for path in sorted([*workflows.glob('*.yml'), *workflows.glob('*.yaml')]):
        yield from inspect_workflow(root, path)
    if (root / '.gitmodules').exists() or (root / '.gitmodules').is_symlink():
        yield '.gitmodules: Git submodules are forbidden'

    for entry in index.stdout.split(b'\0')[:-1]:
        metadata, _, name = entry.partition(b'\t')
        relative = os.fsdecode(name)
        path = root / relative
        if metadata.startswith(b'160000 '):
            yield f'{relative}: Git submodules are forbidden'
        elif not inside(root, relative):
            yield f'{relative}: tracked path points outside the repository'
        elif path.is_file() and not path.is_symlink():
            yield from _text_violations(relative, path.read_bytes())
            if path.name == 'pyproject.toml':
                yield from _project_violations(root, path)


def main() -> int:
    violations = list(check(ROOT))
    for violation in violations:
        print(violation)
    return int(bool(violations))


if __name__ == '__main__':
    raise SystemExit(main())
