"""qarness-web이 다른 저장소의 소스에 기대지 않는지 검사한다.

다음 중 하나라도 있으면 실패한다.

- `qarness-runner`·옛 `qarness` 저장소의 코드를 가리키는 import와 경로·저장소 주소
  (계약이 정한 Runner GHCR 이미지·명세 참조는 소스 경로가 아니므로 허용한다. 아래 `_RUNNER_REFS` 참고)
- git submodule
- `uv.lock`·`pnpm-lock.yaml`의 git 소스 의존성
- 다른 저장소를 checkout하거나 clone하는 워크플로 단계

검사 대상은 git이 추적하는 파일이다. 이 파일은 규칙 자체를 문자열로 담으므로 검사에서 뺀다.

    python scripts/ci/no_cross_repo.py              # 저장소 검사
    python scripts/ci/no_cross_repo.py --self-test  # 위반 표본을 하나씩 넣어 검사기가 잡는지 확인
"""

import argparse
import re
import subprocess
import sys
import tempfile

from dataclasses import dataclass
from pathlib import Path

SELF = 'scripts/ci/no_cross_repo.py'

# 다른 저장소의 Python 패키지: runner와 옛 qarness 저장소의 로컬 MCP와 프로젝트 이름.
_FOREIGN_PY = r'(?:qarness_runner|qarness_mcp|qarness)'
_PY_IMPORT = re.compile(rf'^\s*(?:from\s+{_FOREIGN_PY}(?:\.|\s)|import\s+{_FOREIGN_PY}(?:\.|\s|,|$))', re.MULTILINE)
# 다른 저장소를 가리키는 경로와 주소. qarness-web 자신은 걸리지 않는다.
_PATH_RULES = [
    ('runner-path', re.compile(r'qarness[-_]runner/')),
    ('sibling-path', re.compile(r'\.\./+qarness(?:[-_]runner)?(?:/|["\'`\s]|$)', re.MULTILINE)),
    ('repo-url', re.compile(r'github\.com[:/][\w.-]+/qarness(?:-runner)?(?:\.git)?(?![\w-])')),
    ('old-checkout-path', re.compile(r'VscodeProjects/qarness(?:-runner)?(?![\w-])')),
]
# 계약(E05 x-release)이 정한 Runner GHCR 참조. 레지스트리 산출물 주소이지 소스 경로가 아니므로 runner-path에서 뺀다.
# 이미지는 채널·역할 경로에 digest 고정, 서명 명세는 채널별 release 저장소의 `<runner_release>-<arch>` 태그다.
_RUNNER_REFS = re.compile(
    r'ghcr\.io/jongseonkim/qarness-runner/(?:test|production)/'
    r'(?:(?:daemon|tc|review)@sha256:[0-9a-f]{64}|release:[A-Za-z0-9_][A-Za-z0-9._-]{0,127}-(?:arm64|amd64))'
    r'(?![\w.:@/-])'
)
# 계약 자료(`contracts/`)는 경로 틀(`{channel}/{role}`)과 거절 표본(다른 소유자·경로·태그)으로
# GHCR 참조를 그대로 담는다.
# 이 경로 안에서만 `ghcr.io/<소유자>/qarness-runner/...` 형태 전체를 허용한다. 스키마 패턴의 `ghcr\.io`도 포함한다.
_CONTRACT_DATA = 'contracts/'
_CONTRACT_RUNNER_REFS = re.compile(r'ghcr\\{0,2}\.io/[\w.-]+/qarness-runner/[^\s"\'`]*')
_LOCK_RULES = {
    'uv.lock': [re.compile(r'source\s*=\s*\{\s*git\s*=')],
    'pnpm-lock.yaml': [
        re.compile(r'\btype:\s*git\b'),
        re.compile(r'git\+(?:https?|ssh)://'),
        re.compile(r'codeload\.github\.com'),
        re.compile(r'\bgithub:[\w.-]+/'),
    ],
}
# checkout의 repository 입력, submodule 받기, 직접 clone, 다른 저장소의 액션·재사용 워크플로.
_WORKFLOW_RULES = [
    re.compile(r'^\s*repository\s*:', re.MULTILINE),
    re.compile(r'^\s*submodules\s*:\s*(?!false\b)\S', re.MULTILINE),
    re.compile(r'\b(?:git\s+clone|gh\s+repo\s+clone|git\s+submodule)\b'),
    re.compile(r'uses\s*:\s*["\']?[\w.-]+/qarness(?:-runner)?(?![\w-])'),
]
_TEXT_SUFFIXES = frozenset({
    '.py',
    '.pyi',
    '.ts',
    '.tsx',
    '.js',
    '.mjs',
    '.cjs',
    '.jsx',
    '.json',
    '.toml',
    '.yaml',
    '.yml',
    '.md',
    '.cfg',
    '.ini',
    '.txt',
    '.sh',
    '.env',
    '.example',
    '.html',
    '.css',
    '.lock',
})
_TEXT_NAMES = frozenset({'Dockerfile', 'Makefile', '.gitmodules', '.python-version', '.npmrc', '.gitignore'})


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    detail: str

    def __str__(self) -> str:
        return f'{self.path}: [{self.rule}] {self.detail}'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True, text=True).stdout


def _is_text(path: str) -> bool:
    name = Path(path).name
    return name in _TEXT_NAMES or Path(path).suffix in _TEXT_SUFFIXES or name.startswith('.env')


def _line(text: str, offset: int) -> str:
    start = text.rfind('\n', 0, offset) + 1
    end = text.find('\n', offset)
    return text[start : end if end != -1 else len(text)].strip()


def _allowed_spans(path: str, text: str) -> list[tuple[int, int]]:
    patterns = [_RUNNER_REFS, _CONTRACT_RUNNER_REFS] if path.startswith(_CONTRACT_DATA) else [_RUNNER_REFS]
    return [m.span() for pattern in patterns for m in pattern.finditer(text)]


def _scan_text(path: str, text: str) -> list[Finding]:
    rules: list[tuple[str, re.Pattern[str]]] = [('python-import', _PY_IMPORT), *_PATH_RULES]
    rules += [('git-dependency', pattern) for pattern in _LOCK_RULES.get(Path(path).name, [])]
    if path.startswith(('.github/workflows/', '.github/actions/')):
        rules += [('workflow', pattern) for pattern in _WORKFLOW_RULES]
    allowed = _allowed_spans(path, text)
    return [
        Finding(rule, path, _line(text, m.start()))
        for rule, pattern in rules
        for m in pattern.finditer(text)
        if not (rule == 'runner-path' and any(start <= m.start() < end for start, end in allowed))
    ]


def scan(root: Path) -> list[Finding]:
    findings = [
        Finding('submodule', entry.split('\t', 1)[1], 'git submodule 항목')
        for entry in _git(root, 'ls-files', '-s').splitlines()
        if entry.startswith('160000')
    ]
    for path in filter(None, _git(root, 'ls-files', '-z').split('\0')):
        if path == '.gitmodules':
            findings.append(Finding('submodule', path, '.gitmodules 파일'))
        file = root / path
        if path != SELF and _is_text(path) and file.is_file():
            findings += _scan_text(path, file.read_text(encoding='utf-8', errors='replace'))
    return findings


_CLEAN = {
    'backend/app/user/service.py': 'from backend.common import errors\nimport json\n',
    'frontend/src/main.tsx': "import { App } from '@/app/App'\n",
    'README.md': 'qarness-web 저장소. 대몬은 별도 저장소(qarness-runner)가 맡는다.\n',
    # 계약이 정한 Runner GHCR 참조(이미지 digest, 서명 명세 태그)는 어디서나 허용한다.
    'deploy/local/images.env': 'DAEMON=ghcr.io/jongseonkim/qarness-runner/test/daemon@sha256:' + 'a' * 64 + '\n'
    'RELEASE=ghcr.io/jongseonkim/qarness-runner/production/release:1.0.0-amd64\n',
    # 계약 자료는 경로 틀과 거절 표본도 담는다.
    'contracts/daemon/1.0.0/vectors/x.json': '{"tc": "ghcr.io/other/qarness-runner/test/tc@sha256:abc",'
    ' "pattern": "^ghcr\\\\.io/jongseonkim/qarness-runner/(test|production)/", '
    '"repo": "ghcr.io/jongseonkim/qarness-runner/{channel}/{role}"}\n',
    'uv.lock': '[[package]]\nname = "rfc8785"\nsource = { registry = "https://pypi.org/simple" }\n',
    'frontend/pnpm-lock.yaml': 'packages:\n  react@19.3.1:\n    resolution: {integrity: sha512-x}\n',
    '.github/workflows/ci.yml': 'jobs:\n  a:\n    steps:\n      - uses: actions/checkout@abc\n        with:\n'
    '          persist-credentials: false\n          submodules: false\n',
}
_VIOLATIONS = [
    ('python-import', 'backend/app/release/x.py', 'from qarness_runner.release import verify\n'),
    ('python-import', 'backend/app/release/x.py', 'import qarness_mcp.client\n'),
    ('python-import', 'tests/unit/test_x.py', 'from qarness import backend\n'),
    ('runner-path', 'frontend/src/x.ts', "import { x } from '../../../qarness-runner/src/x'\n"),
    # 계약 경로 밖의 가변 태그·다른 경로, 계약 자료 안이라도 GHCR 참조가 아닌 소스 경로는 계속 막는다.
    ('runner-path', 'deploy/local/images.env', 'X=ghcr.io/jongseonkim/qarness-runner/test/daemon:latest\n'),
    ('runner-path', 'deploy/local/images.env', 'X=ghcr.io/jongseonkim/qarness-runner/test/src/main.py\n'),
    ('runner-path', 'deploy/local/images.env', 'X=ghcr.io/other/qarness-runner/test/tc@sha256:' + 'a' * 64 + '\n'),
    ('runner-path', 'contracts/tooling/x.py', "SRC = '../qarness-runner/daemon/main.py'\n"),
    ('runner-path', 'contracts/daemon/1.0.0/README.md', 'qarness_runner/release.py를 본다\n'),
    ('sibling-path', 'pyproject.toml', '[tool.uv.sources]\nold = { path = "../qarness" }\n'),
    ('repo-url', 'pyproject.toml', 'dependencies = ["x @ git+https://github.com/someone/qarness-runner.git"]\n'),
    ('old-checkout-path', 'scripts/copy.sh', 'cp -r ~/VscodeProjects/qarness/backend backend\n'),
    ('git-dependency', 'uv.lock', '[[package]]\nname = "x"\nsource = { git = "https://example.com/x.git" }\n'),
    ('git-dependency', 'frontend/pnpm-lock.yaml', 'packages:\n  x@1.0.0:\n    resolution: {type: git, repo: y}\n'),
    ('git-dependency', 'frontend/pnpm-lock.yaml', '  x:\n    version: github:someone/x#abc\n'),
    (
        'workflow',
        '.github/workflows/ci.yml',
        '      - uses: actions/checkout@abc\n        with:\n          repository: a/b\n',
    ),
    (
        'workflow',
        '.github/workflows/ci.yml',
        '      - uses: actions/checkout@abc\n        with:\n          submodules: true\n',
    ),
    ('workflow', '.github/workflows/ci.yml', '      - run: git clone https://example.com/a.git\n'),
    ('workflow', '.github/workflows/ci.yml', '      - uses: someone/qarness-runner/.github/actions/x@abc\n'),
]


def _fixture(base: Path, files: dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp(dir=base))
    _git(root, 'init', '-q')
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding='utf-8')
    _git(root, 'add', '-A')
    return root


def self_test() -> list[str]:
    with tempfile.TemporaryDirectory(prefix='no-cross-repo-') as tmp:
        return _self_test(Path(tmp))


def _self_test(base: Path) -> list[str]:
    failures: list[str] = []
    if clean := scan(_fixture(base, _CLEAN)):
        failures.append(f'깨끗한 표본에서 오탐: {[str(f) for f in clean]}')
    for rule, path, text in _VIOLATIONS:
        files = dict(_CLEAN)
        files[path] = files.get(path, '') + text
        if not any(f.rule == rule and f.path == path for f in scan(_fixture(base, files))):
            failures.append(f'놓침: [{rule}] {path}: {text.strip()}')
    submodule = _fixture(base, _CLEAN)
    _git(submodule, 'update-index', '--add', '--cacheinfo', f'160000,{"1" * 40},vendor/runner')
    if not any(f.rule == 'submodule' for f in scan(submodule)):
        failures.append('놓침: [submodule] gitlink 항목')
    if not any(f.rule == 'submodule' for f in scan(_fixture(base, {**_CLEAN, '.gitmodules': '[submodule "x"]\n'}))):
        failures.append('놓침: [submodule] .gitmodules')
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description='qarness-web이 다른 저장소의 소스에 기대지 않는지 검사한다.')
    parser.add_argument('--self-test', action='store_true', help='위반 표본으로 검사기 자신을 시험한다')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    if args.self_test:
        failures = self_test()
        for failure in failures:
            print(failure, file=sys.stderr)
        print(f'no-cross-repo self-test: {len(_VIOLATIONS) + 3 - len(failures)}/{len(_VIOLATIONS) + 3} ok')
        return 1 if failures else 0
    findings = scan(args.root)
    for finding in findings:
        print(finding, file=sys.stderr)
    print(f'no-cross-repo: {len(findings)} finding(s)')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main())
