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


def changed_paths(event: str, before: str, head: str) -> tuple[str, list[str], str]:
    if git('rev-parse', '--is-shallow-repository').strip() != b'false':
        raise ValueError('complete Git history is required')

    base_note = ''
    if event == 'workflow_dispatch':
        if dispatch_branch_ref() == 'refs/heads/main':
            before = git('rev-parse', '--verify', f'{head}^1').decode().strip()
        else:
            try:
                before = git('merge-base', 'refs/remotes/origin/main', head).decode().strip()
            except subprocess.CalledProcessError as error:
                raise ValueError('could not find a merge-base with origin/main') from error
            base_note = ' (merge-base with `origin/main`)'
    elif event != 'push':
        raise ValueError(f'unsupported event: {event}')

    for sha in (before, head):
        if not re.fullmatch(r'[0-9a-f]{40}', sha) or sha == '0' * 40:
            raise ValueError('both comparison endpoints must have a nonzero commit SHA')
        if git('cat-file', '-t', sha).strip() != b'commit':
            raise ValueError('both comparison endpoints must be commits')

    # Treat renames as a removal and an addition, so both paths select jobs.
    paths = git('diff', '--no-renames', '--name-only', '-z', before, head, '--')
    return before, [os.fsdecode(path) for path in paths.split(b'\0') if path], base_note


def scopes(paths: list[str]) -> dict[str, bool]:
    common = any(path in COMMON_FILES or path.startswith(('protocol/', '.github/')) for path in paths)
    controller = any(
        path in CONTROLLER_FILES
        or path.startswith(('backend/', 'frontend/', 'tests/', 'deploy/controller/'))
        or (path.startswith('deploy/compose.') and path.count('/') == 1)
        for path in paths
    )
    daemon = any(path.startswith(('daemon/', 'workers/', 'deploy/daemon/')) for path in paths)
    return {
        'common': common,
        'controller': controller or common,
        'daemon': daemon or common,
        'r5': daemon,
        'author_mcp': any(path.startswith('tools/author_mcp/') for path in paths),
    }


def main() -> int:
    summary = Path(os.environ['GITHUB_STEP_SUMMARY'])
    head = os.environ['GITHUB_SHA']
    try:
        before, paths, base_note = changed_paths(
            os.environ['GITHUB_EVENT_NAME'], os.environ.get('PUSH_BEFORE', ''), head
        )
    except (ValueError, subprocess.CalledProcessError) as error:
        with summary.open('a', encoding='utf-8') as stream:
            print(f'CI path selection failed: {error}', file=stream)
        print(f'CI path selection failed: {error}')
        return 1

    selected = scopes(paths)
    with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as output:
        print(f'base_sha={before}', file=output)
        for name, enabled in selected.items():
            print(f'{name}={str(enabled).lower()}', file=output)

    with summary.open('a', encoding='utf-8') as stream:
        print('### CI path selection\n', file=stream)
        print(f'- Base: `{before}`{base_note}. Target: `{head}`.', file=stream)
        print(f'- Compared paths: {len(paths)}. Common paths changed: {selected["common"]}.', file=stream)
        print(
            '- Always run: path selection, full-history Gitleaks, boundaries, Alembic baseline and E01 copies.',
            file=stream,
        )
        for name, reason in (
            ('controller', 'no controller or common paths changed'),
            ('daemon', 'no daemon or common paths changed'),
            ('r5', 'no daemon, worker or daemon deployment paths changed'),
        ):
            result = 'selected' if selected[name] else f'skipped ({reason})'
            print(f'- {name}: {result}.', file=stream)
        author_reason = (
            'independent CI starts in story 5.2' if selected['author_mcp'] else 'no author MCP paths changed'
        )
        print(f'- Author MCP: skipped ({author_reason}).', file=stream)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
