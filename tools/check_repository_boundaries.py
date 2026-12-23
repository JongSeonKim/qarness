"""Check repository boundaries that the Python import graph does not cover."""

import ast
import os
import re
import shlex
import subprocess
import tomllib

from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator


ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_TOOL_IMPORTS = {
    'backend',
    'app',
    'frontend',
    'qarness_web',
    'author_mcp',
    'qarness_mcp',
    'qarness_author_mcp',
}
MOCK_IDENTIFIERS = ('mock', '모의', 'qarness-mock-daemon')
PRODUCT = ('backend/', 'tools/author_mcp/qarness_author_mcp/')
SIBLING_PATH = re.compile(
    r'\.\./qarness(?:-web|-legacy)?/|qarness-web/(?:backend|frontend)/|tools/qarness_mcp/'  # boundary: allow
)
PINNED_ACTION = re.compile(r'[^@\s]+@[0-9a-fA-F]{40}')
PINNED_IMAGE = re.compile(r'docker://[^@\s]+@sha256:[0-9a-f]{64}')
THIS_REPO = re.compile(r'jongseonkim/qarness|\$\{\{\s*github\.repository\s*\}\}', re.IGNORECASE)


def absolute_imports(tree: ast.AST) -> Iterator[tuple[str, int]]:
    """Yield absolute import names and source line numbers."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                yield f'{node.module}.{alias.name}', node.lineno


def _tool_import_violations(path: str, tree: ast.AST) -> Iterator[str]:
    if (
        path.startswith(('.github/scripts/', 'tools/'))
        and '/tests/' not in path
        and not path.startswith(('tools/author_mcp/', 'tools/mock_daemon/'))
    ):
        for module, line in absolute_imports(tree):
            if module.partition('.')[0] in FORBIDDEN_TOOL_IMPORTS:
                yield f'{path}:{line}: forbidden development-tool import {module}'
    if path.startswith('tools/author_mcp/qarness_author_mcp/'):
        for module, line in absolute_imports(tree):
            if module.partition('.')[0] in FORBIDDEN_TOOL_IMPORTS - {'qarness_author_mcp'}:
                yield f'{path}:{line}: forbidden author package import {module}'
    if path.startswith('tools/mock_daemon/'):
        for module, line in absolute_imports(tree):
            if module.partition('.')[0] in FORBIDDEN_TOOL_IMPORTS:
                yield f'{path}:{line}: forbidden mock daemon import {module}'


def python_violations(path: str, source: bytes) -> Iterator[str]:
    tree = ast.parse(source, filename=path)
    yield from _tool_import_violations(path, tree)
    if path.startswith(PRODUCT):
        yield from _dynamic_violations(path, tree)


def _dynamic_violations(path: str, tree: ast.AST) -> Iterator[str]:
    # Track import statements and their aliases. Arbitrary variable assignments are outside this check.
    module_aliases = {'importlib': 'importlib', 'builtins': 'builtins'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in {'importlib', 'builtins'}:
                    module_aliases[alias.asname or alias.name] = alias.name
    for module, line in absolute_imports(tree):
        if module in {'importlib.import_module', 'importlib.*', 'builtins.__import__', 'builtins.*'}:
            yield f'{path}:{line}: dynamic imports are forbidden in product code'
    for node in ast.walk(tree):
        if (isinstance(node, ast.Name) and node.id == '__import__') or (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and (module_aliases.get(node.value.id), node.attr)
            in {('importlib', 'import_module'), ('builtins', '__import__')}
        ):
            yield f'{path}:{node.lineno}: dynamic imports are forbidden in product code'


def inside(root: Path, value: str) -> bool:
    return not Path(value).is_absolute() and (root / value).resolve().is_relative_to(root)


SCOPED_JOBS = {
    'controller-checks': 'controller_checks',
    'controller-tests': 'controller',
    'controller-image': 'controller_image',
    'author-mcp-wheel': 'author_mcp',
}
CI_JOBS = ('paths', 'boundaries', 'secrets', *SCOPED_JOBS)
PATH_OUTPUTS = ('common', *SCOPED_JOBS.values())


def _required_jobs(jobs: dict[str, Any], required: tuple[str, ...], relative: Path) -> Iterator[str]:
    for name in required:
        if name not in jobs:
            yield f'{relative}: missing required job {name}'
    result = jobs.get('result', {})
    if result.get('if') != 'always()' or set(result.get('needs', [])) != set(required):
        yield f'{relative}: result must always aggregate all required jobs'
    steps = result.get('steps', [])
    if 'continue-on-error' in result or any('continue-on-error' in step for step in steps):
        yield f'{relative}: result and its steps must not use continue-on-error'
    if not any(
        step.get('run') == 'python3 .github/scripts/ci_results.py'
        and not step.get('if')
        and step.get('env', {}).get('CI_NEEDS') == '${{ toJSON(needs) }}'
        for step in steps
    ):
        yield f'{relative}: missing required result check'


def _ci_conditions(jobs: dict[str, Any], relative: Path) -> Iterator[str]:
    paths = jobs.get('paths', {}).get('outputs', {})
    for output in PATH_OUTPUTS:
        if paths.get(output) != f'${{{{ steps.paths.outputs.{output} }}}}':
            yield f'{relative}: missing or invalid path output {output}'
    for job, scope in SCOPED_JOBS.items():
        config = jobs.get(job, {})
        if config.get('needs') != 'paths' or config.get('if') != f"needs.paths.outputs.{scope} == 'true'":
            yield f'{relative}: {job} must use its path condition'
    if 'paths' not in jobs or jobs['paths'].get('if') or jobs['paths'].get('needs'):
        yield f'{relative}: path selection must run first and without conditions'
    for job in ('boundaries', 'secrets'):
        if jobs.get(job, {}).get('if') != '${{ !cancelled() }}' or jobs[job].get('needs') != 'paths':
            yield f'{relative}: {job} must run after path selection even if it failed'


def _verification_policy(workflow: dict[str, Any], relative: Path) -> Iterator[str]:
    readonly = {'contents': 'read'}
    if workflow.get('permissions') != readonly:
        yield f'{relative}: verification must grant only contents: read'
    events = workflow.get('on')
    jobs = workflow.get('jobs', {})
    if events != {
        'push': {'branches': ['main']},
        'pull_request': {'branches': ['main']},
        'merge_group': {'types': ['checks_requested']},
        'workflow_dispatch': '',
    }:
        yield f'{relative}: CI must use the approved main, pull request, merge queue and manual triggers'
    yield from _required_jobs(jobs, CI_JOBS, relative)
    yield from _ci_conditions(jobs, relative)

    for name, job in jobs.items():
        if job.get('permissions', readonly) != readonly or 'secrets' in job:
            yield f'{relative}: {name} must use read-only contents and no passed secrets'


def _shell_commands(script: str) -> Iterator[list[str]]:
    # Parse literal shell words across line continuations and command separators.
    script = re.sub(r'\$\{\{\s*github\.workspace\s*\}\}|\$\{GITHUB_WORKSPACE\}|\$GITHUB_WORKSPACE\b', '.', script)
    script = re.sub(r'\$\{\{.*?\}\}', 'ACTION_EXPRESSION', script, flags=re.DOTALL).replace('\\\n', ' ')
    for line in script.splitlines():
        words = shlex.shlex(line, posix=True, punctuation_chars=';&|()')
        words.whitespace_split = True
        command: list[str] = []
        for word in words:
            if word and set(word) <= set(';&|()'):
                if command:
                    yield command
                command = []
            else:
                command.append(word)
        if command:
            yield command


def _workflow_run(root: Path, relative: Path, script: str) -> Iterator[str]:
    for command in _shell_commands(script):
        violation = _shell_violation(root, command)
        if violation:
            yield f'{relative}: {violation}'


def _shell_violation(root: Path, command: list[str]) -> str | None:
    for index, word in enumerate(command):
        args = command[index + 1 :]
        tool = Path(word).name
        if tool == 'docker' and (build_args := _docker_build_args(args)) is not None:
            if any(_external_build_path(root, path) for path in _docker_build_paths(build_args)):
                return 'external Docker build input in shell command'
            return None
        if tool == 'git' and _external_git(args):
            return 'external Git source in shell command'

    for word in command:
        value = word.partition('=')[2] if '=' in word else word
        if '..' in Path(value).parts and not inside(root, value):
            return 'shell path points outside the repository'
    return None


def _external_git(args: list[str]) -> bool:
    for index, verb in enumerate(args):
        if (
            verb in {'-C', '--git-dir', '--work-tree'}
            and index + 1 < len(args)
            and args[index + 1].startswith(('/', '~/'))
        ):
            return True
        if verb.startswith(('--git-dir=/', '--work-tree=/', '-C/')):
            return True
        if verb == 'clone':
            return True
        if verb == 'fetch':
            operands = [arg for arg in args[index + 1 :] if not arg.startswith('-')]
            return (
                any(arg in {'--all', '--multiple'} for arg in args)
                or bool(operands and operands[0] != 'origin')
                or any('remote.origin.' in arg or 'insteadof=' in arg.lower() for arg in args[:index])
            )
        if verb in {'checkout', 'switch'}:
            return any('://' in arg or arg.startswith(('git@', '/')) for arg in args[index + 1 :])
    return False


# Value-taking Docker build options. Only the context and explicit source options are checked.
_BUILD_VALUE_OPTIONS = frozenset(
    """
    -f -m -o -t --add-host --allow --annotation --attest --build-arg --build-context --builder
    --cache-from --cache-to --call --cgroup-parent --cpu-period --cpu-quota --cpu-shares --cpuset-cpus
    --cpuset-mems --file --iidfile --isolation --label --memory --memory-swap --metadata-file --network
    --no-cache-filter --output --platform --policy --progress --resource --secret --security-opt
    --shm-size --ssh --tag --target --ulimit
""".split()
)


def _docker_build_args(args: list[str]) -> list[str] | None:
    if args[:2] in (['buildx', 'build'], ['buildx', 'b'], ['builder', 'build'], ['image', 'build']):
        return args[2:]
    return args[1:] if args[:1] == ['build'] else None


def _docker_build_paths(args: list[str]) -> Iterator[str]:
    words = iter(args)
    for word in words:
        if word == '--':
            yield from words
            return
        if word == '-' or not word.startswith('-'):
            yield word
            continue
        flag, separator, value = word.partition('=')
        if not flag.startswith('--') and len(flag) > 2 and flag[:2] in _BUILD_VALUE_OPTIONS:
            flag, separator, value = flag[:2], '=', word[2:]
        if flag in _BUILD_VALUE_OPTIONS and not separator:
            value = next(words, '')
        if flag == '--build-context':
            yield value.partition('=')[2]
        elif flag in {'-f', '--file'}:
            yield value


def _external_build_path(root: Path, value: str) -> bool:
    return value.startswith(('~/', 'git@')) or '://' in value or not (root / value).resolve().is_relative_to(root)


def _workflow_step(root: Path, relative: Path, fields: dict[str, Any]) -> Iterator[str]:
    yield from _workflow_run(root, relative, fields.get('run', ''))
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
    if path.name == 'ci.yml':
        yield from _verification_policy(workflow, relative)
    else:
        events = workflow.get('on')
        if events not in ('workflow_dispatch', ['workflow_dispatch']) and not (
            isinstance(events, dict) and set(events) == {'workflow_dispatch'}
        ):
            yield f'{relative}: additional workflows must use workflow_dispatch only'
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


def _mock_text_violations(relative: str, text: str) -> Iterator[str]:
    lowered = text.lower()
    if relative.startswith('backend/app/'):
        for identifier in MOCK_IDENTIFIERS:
            if identifier.lower() in lowered:
                yield f'{relative}: backend app contains mock identifier {identifier}'
    if relative.startswith(('deploy/', '.github/workflows/')):
        for identifier in ('mock_daemon', 'qarness-mock-daemon', 'qarness_mock_daemon'):
            if identifier in lowered:
                yield f'{relative}: deploy or release references mock daemon'


def _text_violations(relative: str, content: bytes) -> Iterator[str]:
    if relative.endswith('.py'):
        yield from python_violations(relative, content)
    if b'\0' not in content:
        text = content.decode(errors='surrogateescape')
        yield from _mock_text_violations(relative, text)
        for number, line in enumerate(text.splitlines(), 1):
            if SIBLING_PATH.search(line) and 'boundary: allow' not in line:
                yield f'{relative}:{number}: forbidden sibling repository path'


def check(root: Path) -> Iterator[str]:
    """Check tracked sources, workflow settings, and dependency paths."""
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
