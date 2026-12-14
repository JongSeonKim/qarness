"""GitHub 워크플로가 저장소의 절차 규칙을 지키는지 검사한다.

브랜치 보호와 보호 환경이 없는 저장소라서, 다음을 CI가 대신 확인한다(AGENTS.md의 절차 규칙).

- 게시 워크플로 `contract-publish.yml`은 `workflow_dispatch`로만 실행된다. 게시하는 작업은 게시 전에
  `refs/heads/main` 확인 단계와 `git merge-base --is-ancestor` 조상 확인 단계를 거친다.
- 모든 워크플로는 최상위 `permissions`를 적는다. `contents: write`와 `write-all`은 어디에도 없고,
  `packages: write`는 게시 워크플로의 작업 수준에만 있다.
- 다른 저장소의 액션과 재사용 워크플로는 40자리 커밋 SHA로 고정한다. Docker 액션은 `@sha256:` digest로 고정한다.

    uv run python scripts/ci/workflow_guard.py              # 저장소 검사
    uv run python scripts/ci/workflow_guard.py --self-test  # 표본 워크플로로 검사기 자신을 시험
"""

import argparse
import re
import sys
import tempfile

from pathlib import Path
from typing import Any, cast

import yaml

PUBLISH_WORKFLOW = 'contract-publish.yml'
_SHA_PINNED = re.compile(r'^[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}$')
_DIGEST_PINNED = re.compile(r'^docker://[^@\s]+@sha256:[0-9a-f]{64}$')
_MAIN_CHECK = re.compile(r'refs/heads/main')
_ANCESTOR_CHECK = re.compile(r'git\s+merge-base\s+--is-ancestor\b')

type Mapping = dict[Any, Any]


def _mapping(value: object) -> Mapping:
    return cast('Mapping', value) if isinstance(value, dict) else {}


def _triggers(workflow: Mapping) -> set[str]:
    # PyYAML(YAML 1.1)은 `on` 키를 True로 읽는다.
    on = workflow.get('on', workflow.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return {str(item) for item in cast('list[object]', on)}
    return {str(key) for key in _mapping(on)}


def _write_scopes(permissions: object) -> set[str]:
    if isinstance(permissions, str):
        return {'write-all'} if permissions == 'write-all' else set()
    return {str(scope) for scope, level in _mapping(permissions).items() if level == 'write'}


def _steps(job: Mapping) -> list[Mapping]:
    steps = job.get('steps')
    return [_mapping(step) for step in cast('list[object]', steps)] if isinstance(steps, list) else []


def _check_pins(name: str, workflow: Mapping) -> list[str]:
    errors: list[str] = []
    for job_id, job_value in _mapping(workflow.get('jobs')).items():
        job = _mapping(job_value)
        uses = [job['uses']] if 'uses' in job else []
        uses += [step['uses'] for step in _steps(job) if 'uses' in step]
        for ref in map(str, uses):
            if ref.startswith('./'):
                continue
            pinned = _DIGEST_PINNED if ref.startswith('docker://') else _SHA_PINNED
            if not pinned.match(ref):
                errors.append(f'{name}: 작업 {job_id}의 `{ref}`가 커밋 SHA(또는 이미지 digest)로 고정되지 않았습니다')
    return errors


def _check_permissions(name: str, workflow: Mapping) -> list[str]:
    errors: list[str] = []
    if 'permissions' not in workflow:
        errors.append(f'{name}: 최상위 permissions가 없습니다(기본 권한을 contents: read로 적습니다)')
    elif top := _write_scopes(workflow['permissions']):
        errors.append(f'{name}: 최상위 permissions에 쓰기 권한 {sorted(top)}가 있습니다')
    for job_id, job_value in _mapping(workflow.get('jobs')).items():
        scopes = _write_scopes(_mapping(job_value).get('permissions'))
        allowed = {'packages'} if name == PUBLISH_WORKFLOW else set()
        if extra := scopes - allowed:
            errors.append(f'{name}: 작업 {job_id}에 허용되지 않은 쓰기 권한 {sorted(extra)}가 있습니다')
    return errors


def _check_publish(name: str, workflow: Mapping) -> list[str]:
    errors: list[str] = []
    if (triggers := _triggers(workflow)) != {'workflow_dispatch'}:
        errors.append(f'{name}: 트리거는 workflow_dispatch 하나여야 합니다(지금: {sorted(triggers)})')
    for job_id, job_value in _mapping(workflow.get('jobs')).items():
        job = _mapping(job_value)
        if 'packages' not in _write_scopes(job.get('permissions')):
            continue
        runs = [str(step.get('run', '')) for step in _steps(job)]
        main_at = next((i for i, run in enumerate(runs) if _MAIN_CHECK.search(run)), None)
        ancestor_at = next((i for i, run in enumerate(runs) if _ANCESTOR_CHECK.search(run)), None)
        if main_at is None:
            errors.append(f'{name}: 게시 작업 {job_id}에 refs/heads/main 확인 단계가 없습니다')
        if ancestor_at is None:
            errors.append(f'{name}: 게시 작업 {job_id}에 git merge-base --is-ancestor 확인 단계가 없습니다')
        checks_end = max(main_at or 0, ancestor_at or 0)
        if any('oras' in run for run in runs[:checks_end]):
            errors.append(f'{name}: 게시 작업 {job_id}가 main·조상 확인보다 먼저 oras를 실행합니다')
    return errors


def check(workflows_dir: Path) -> list[str]:
    errors: list[str] = []
    files = sorted([*workflows_dir.glob('*.yml'), *workflows_dir.glob('*.yaml')])
    for file in files:
        workflow = _mapping(yaml.safe_load(file.read_text(encoding='utf-8')))
        errors += _check_pins(file.name, workflow)
        errors += _check_permissions(file.name, workflow)
        if file.name == PUBLISH_WORKFLOW:
            errors += _check_publish(file.name, workflow)
    return errors


_PIN = 'actions/checkout@' + 'a' * 40
_CI = f"""
on: {{pull_request: {{}}, push: {{branches: [main]}}}}
permissions: {{contents: read}}
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: {_PIN}
      - uses: ./.github/actions/local
      - run: echo ok
"""
_PUBLISH = f"""
on:
  workflow_dispatch:
    inputs: {{rc: {{required: true}}}}
permissions: {{contents: read}}
jobs:
  publish:
    runs-on: ubuntu-latest
    permissions: {{contents: read, packages: write}}
    steps:
      - run: test "$GITHUB_REF" = refs/heads/main
      - uses: {_PIN}
        with: {{fetch-depth: 0}}
      - run: git merge-base --is-ancestor "$GITHUB_SHA" origin/main
      - run: oras push ghcr.io/x/contract-daemon:1.0.0-rc.1 bundle.tar
"""
# (설명, 파일 이름, 내용, 기대: 통과 여부)
_CASES: list[tuple[str, str, str, bool]] = [
    ('게시 워크플로가 없을 때 ci만 검사', 'ci.yml', _CI, True),
    ('규칙을 지킨 게시 워크플로', PUBLISH_WORKFLOW, _PUBLISH, True),
    ('태그로 고정한 액션', 'ci.yml', _CI.replace(_PIN, 'actions/checkout@v7'), False),
    ('짧은 SHA로 고정한 액션', 'ci.yml', _CI.replace(_PIN, 'actions/checkout@aaaaaaa'), False),
    ('digest 없는 Docker 액션', 'ci.yml', _CI.replace(_PIN, 'docker://alpine:3'), False),
    ('고정하지 않은 재사용 워크플로', 'ci.yml', _CI + '  reuse:\n    uses: o/r/.github/workflows/x.yml@main\n', False),
    ('최상위 permissions 없음', 'ci.yml', _CI.replace('permissions: {contents: read}\n', ''), False),
    ('ci 최상위에 contents: write', 'ci.yml', _CI.replace('contents: read', 'contents: write'), False),
    ('ci 최상위에 write-all', 'ci.yml', _CI.replace('{contents: read}', 'write-all'), False),
    (
        'ci 작업에 packages: write',
        'ci.yml',
        _CI.replace('    runs-on:', '    permissions: {packages: write}\n    runs-on:'),
        False,
    ),
    (
        '게시 최상위에 packages: write',
        PUBLISH_WORKFLOW,
        _PUBLISH.replace('{contents: read}\n', '{packages: write}\n'),
        False,
    ),
    (
        '게시 작업에 contents: write',
        PUBLISH_WORKFLOW,
        _PUBLISH.replace('contents: read, packages', 'contents: write, packages'),
        False,
    ),
    ('게시에 push 트리거 추가', PUBLISH_WORKFLOW, _PUBLISH.replace('on:\n', 'on:\n  push: {}\n'), False),
    ('게시에 workflow_call 추가', PUBLISH_WORKFLOW, _PUBLISH.replace('on:\n', 'on:\n  workflow_call: {}\n'), False),
    (
        '게시에 main 확인 없음',
        PUBLISH_WORKFLOW,
        _PUBLISH.replace('test "$GITHUB_REF" = refs/heads/main', 'true'),
        False,
    ),
    ('게시에 조상 확인 없음', PUBLISH_WORKFLOW, _PUBLISH.replace('git merge-base --is-ancestor', 'git log'), False),
    (
        '확인 전에 oras push',
        PUBLISH_WORKFLOW,
        _PUBLISH.replace(
            '      - run: test "$GITHUB_REF"', '      - run: oras push x\n      - run: test "$GITHUB_REF"'
        ),
        False,
    ),
]


def self_test() -> list[str]:
    failures: list[str] = []
    for label, name, text, should_pass in _CASES:
        with tempfile.TemporaryDirectory(prefix='workflow-guard-') as tmp:
            (Path(tmp) / 'ci.yml').write_text(_CI, encoding='utf-8')
            (Path(tmp) / name).write_text(text, encoding='utf-8')
            errors = check(Path(tmp))
        if should_pass and errors:
            failures.append(f'오탐 ({label}): {errors}')
        if not should_pass and not errors:
            failures.append(f'놓침 ({label})')
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description='GitHub 워크플로가 저장소의 절차 규칙을 지키는지 검사한다.')
    parser.add_argument('--self-test', action='store_true', help='표본 워크플로로 검사기 자신을 시험한다')
    parser.add_argument('--workflows', type=Path, default=Path(__file__).resolve().parents[2] / '.github' / 'workflows')
    args = parser.parse_args()
    if args.self_test:
        failures = self_test()
        for failure in failures:
            print(failure, file=sys.stderr)
        print(f'workflow-guard self-test: {len(_CASES) - len(failures)}/{len(_CASES)} ok')
        return 1 if failures else 0
    errors = check(args.workflows)
    for error in errors:
        print(error, file=sys.stderr)
    print(f'workflow-guard: {len(errors)} problem(s)')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
