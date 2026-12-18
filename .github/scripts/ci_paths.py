"""Select CI jobs by comparing the two Git trees for an Actions event."""

import os
import re
import subprocess

from pathlib import Path

COMMON_FILES = {
    'pyproject.toml',
    'uv.lock',
    '.pre-commit-config.yaml',
    '.python-version',
    '.dockerignore',
    'tools/check_repository_boundaries.py',
}
CONTROLLER_FILES = {'deploy/seaweedfs-loopback.json', 'alembic.ini'}


def git(*args: str) -> bytes:
    return subprocess.run(['git', *args], check=True, capture_output=True).stdout


def dispatch_branch_ref() -> str:
    ref = os.environ.get('GITHUB_REF')
    if not ref:
        name = os.environ.get('GITHUB_REF_NAME')
        if not name:
            raise ValueError('workflow_dispatch requires GITHUB_REF or GITHUB_REF_NAME')
        ref = f'refs/heads/{name}'

    if not ref.startswith('refs/heads/'):
        raise ValueError(f'workflow_dispatch requires a branch ref, got {ref!r}')
    try:
        git('check-ref-format', ref)
    except subprocess.CalledProcessError as error:
        raise ValueError(f'workflow_dispatch received an invalid branch ref: {ref!r}') from error
    return ref


def changed_paths(event: str, before: str, head: str) -> tuple[str, list[str]]:
    if git('rev-parse', '--is-shallow-repository').strip() != b'false':
        raise ValueError('complete Git history is required')

    if event == 'workflow_dispatch':
        if dispatch_branch_ref() != 'refs/heads/main':
            raise ValueError('workflow_dispatch is allowed only on main')
        before = git('rev-parse', '--verify', f'{head}^1').decode().strip()
    elif event not in ('push', 'pull_request', 'merge_group'):
        raise ValueError(f'unsupported event: {event}')

    for sha in (before, head):
        if not re.fullmatch(r'[0-9a-f]{40}', sha) or sha == '0' * 40:
            raise ValueError('both comparison endpoints must have a nonzero commit SHA')
        if git('cat-file', '-t', sha).strip() != b'commit':
            raise ValueError('both comparison endpoints must be commits')

    # Treat renames as a removal and an addition, so both paths select jobs.
    paths = git('diff', '--no-renames', '--name-only', '-z', before, head, '--')
    return before, [os.fsdecode(path) for path in paths.split(b'\0') if path]


def scopes(paths: list[str], event: str) -> dict[str, bool]:
    common = event != 'pull_request' or any(path in COMMON_FILES or path.startswith('.github/') for path in paths)
    backend = any(path.startswith('backend/') or path == 'alembic.ini' for path in paths)
    web = any(path.startswith('frontend/') for path in paths)
    tests = any(path.startswith('tests/') for path in paths)
    compose = any(path.startswith('deploy/compose.') and path.count('/') == 1 for path in paths)
    test_stack = any(path in CONTROLLER_FILES or path == 'deploy/compose.ci.yml' for path in paths)
    image = any(path == 'README.md' or path.startswith('deploy/controller/') for path in paths)
    author_mcp = any(path.startswith('tools/author_mcp/') for path in paths)
    return {
        'common': common,
        'controller': common or backend or tests or compose or test_stack,
        'controller_checks': common or backend or web or tests,
        'controller_image': common or backend or web or image,
        'author_mcp': common or backend or tests or test_stack or author_mcp,
    }


def main() -> int:
    summary = Path(os.environ['GITHUB_STEP_SUMMARY'])
    head = os.environ['GITHUB_SHA']
    try:
        event = os.environ['GITHUB_EVENT_NAME']
        before, paths = changed_paths(event, os.environ.get('CI_BASE_SHA', ''), head)
    except (ValueError, subprocess.CalledProcessError) as error:
        with summary.open('a', encoding='utf-8') as stream:
            print(f'CI path selection failed: {error}', file=stream)
        print(f'CI path selection failed: {error}')
        return 1

    selected = scopes(paths, event)
    with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as output:
        for name, enabled in selected.items():
            print(f'{name}={str(enabled).lower()}', file=output)

    with summary.open('a', encoding='utf-8') as stream:
        print('### CI path selection\n', file=stream)
        print(f'- Base: `{before}`. Target: `{head}`.', file=stream)
        print(f'- Compared paths: {len(paths)}. Event: {event}.', file=stream)
        print('- Always run: path selection, full-history Gitleaks, boundaries and Alembic baseline.', file=stream)
        for name, enabled in selected.items():
            if name != 'common':
                status = 'selected' if enabled else 'outside the pull request change scope'
                print(f'- {name}: {status}.', file=stream)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
