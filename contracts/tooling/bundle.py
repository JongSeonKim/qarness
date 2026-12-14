"""SHA256SUMS, 묶음 digest, 릴리스 예시, 결정적 tar, 묶음 전체 검사."""

import gzip
import io
import re
import tarfile
import tempfile

from dataclasses import dataclass, field
from pathlib import Path

from contracts.tooling.authoring import VECTOR_FILES, generate
from contracts.tooling.common import (
    EXAMPLES_DIR,
    EXAMPLE_FILES,
    PROTOCOL,
    SUMS_NAME,
    UNLISTED,
    b64url,
    read_json,
    sha256_hex,
)
from contracts.tooling.keys import KEYS_DIR, RELEASE_KEY, load_keys
from contracts.tooling.reference import Bundle, ReleasePolicy, canonical, check_release, run_vector
from contracts.tooling.vault import Source, check_source

ARCHIVE_NAME = f'contract-daemon-{PROTOCOL}.tar.gz'
_SUMS_LINE = re.compile(rb'^[0-9a-f]{64}  [^\n]+\n$')


def files(bundle: Path) -> list[str]:
    """묶음의 모든 파일(묶음 루트 기준 POSIX 경로), 경로 바이트 순."""
    paths = [path.relative_to(bundle).as_posix() for path in bundle.rglob('*') if path.is_file()]
    return sorted(paths, key=lambda path: path.encode())


def render_sums(bundle: Path) -> bytes:
    """`<소문자 hex 64자><공백 2칸><경로>\\n`. 경로 바이트 순, LF, 끝 LF. 목록 자신과 릴리스 예시는 뺀다."""
    lines = [f'{sha256_hex((bundle / path).read_bytes())}  {path}\n' for path in files(bundle) if path not in UNLISTED]
    return ''.join(lines).encode()


def contract_sha256(bundle: Path) -> str:
    """묶음 digest = SHA256SUMS 파일 원본 바이트의 SHA-256(E05 x-bundle.contract_sha256)."""
    return sha256_hex((bundle / SUMS_NAME).read_bytes())


def render_examples(bundle: Path, digest: str) -> dict[str, bytes]:
    """이 묶음 digest를 담은 test 채널 릴리스 명세와 분리 서명. 명세와 서명은 RFC 8785 바이트이고 끝 개행이 없다."""
    release = read_json(bundle / 'vectors/fixtures.json')['release'] | {'contract_sha256': digest}
    data = canonical(release)
    key = load_keys(bundle)[RELEASE_KEY]
    signature = key.sign(data)
    tampered = bytes([signature[0] ^ 1]) + signature[1:]
    return {
        'release.json': data,
        'release.sig': canonical({'key_id': key.key_id, 'signature': b64url(signature)}),
        'release.tampered.sig': canonical({'key_id': key.key_id, 'signature': b64url(tampered)}),
    }


def write_all(bundle: Path, source: Source) -> str:
    """기계 생성 파일 → SHA256SUMS → 릴리스 예시 순서로 쓰고 묶음 digest를 돌려준다."""
    generate(bundle, source)
    (bundle / SUMS_NAME).write_bytes(render_sums(bundle))
    digest = contract_sha256(bundle)
    for name, data in render_examples(bundle, digest).items():
        (bundle / EXAMPLES_DIR / name).parent.mkdir(parents=True, exist_ok=True)
        (bundle / EXAMPLES_DIR / name).write_bytes(data)
    return digest


def build_archive(bundle: Path) -> bytes:
    """결정적 tar.gz. 경로 바이트 순, mtime 0, uid/gid 0, 이름 없음, 권한 0644/0755.

    gzip 헤더에는 파일 이름과 시각을 넣지 않는다(`gzip -n`과 같음).
    """
    paths = files(bundle)
    directories = sorted({parent.as_posix() for path in paths for parent in Path(path).parents if parent != Path()})
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted([*directories, *paths], key=lambda item: item.encode()):
            info = tarfile.TarInfo(name)
            info.mtime = info.uid = info.gid = 0
            info.uname = info.gname = ''
            if name in directories:
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            else:
                data = (bundle / name).read_bytes()
                info.size, info.mode = len(data), 0o644
                tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=out, compresslevel=9, mtime=0) as archive:
        archive.write(raw.getvalue())
    return out.getvalue()


@dataclass
class Report:
    contract_sha256: str = ''
    counts: dict[str, int] = field(default_factory=dict[str, int])
    problems: list[str] = field(default_factory=list[str])


def _check_layout(bundle: Path, report: Report) -> None:
    sums = (bundle / SUMS_NAME).read_bytes()
    if any(not _SUMS_LINE.match(line) for line in sums.splitlines(keepends=True)) or not sums.endswith(b'\n'):
        report.problems.append('SHA256SUMS 줄 형식이 `<hex64>  <경로>\\n`이 아닙니다')
    if sums != render_sums(bundle):
        report.problems.append('SHA256SUMS가 파일 내용과 다릅니다(파일 변경·추가·삭제)')
    for name in EXAMPLE_FILES:
        if not (bundle / EXAMPLES_DIR / name).is_file():
            report.problems.append(f'{EXAMPLES_DIR}/{name}이 없습니다')
    for path in files(bundle):
        if b'PRIVATE KEY' in (bundle / path).read_bytes() and not path.startswith(f'{KEYS_DIR}/'):
            report.problems.append(f'{path}: 시험 키 디렉터리 밖에 개인키가 있습니다')


def _check_generated(bundle: Path, report: Report) -> None:
    """원본 사본에서 다시 만든 결과가 커밋된 묶음과 바이트 단위로 같은지 본다."""
    source = Source()
    report.problems += [f'원본 계약 시험: {problem}' for problem in check_source(source)]
    with tempfile.TemporaryDirectory(prefix='contract-generate-') as tmp:
        fresh = Path(tmp)
        for path in files(bundle):
            if path.endswith('README.md'):
                (fresh / path).parent.mkdir(parents=True, exist_ok=True)
                (fresh / path).write_bytes((bundle / path).read_bytes())
        write_all(fresh, source)
        expected, actual = files(fresh), files(bundle)
        if expected != actual:
            report.problems.append(f'다시 만든 파일 목록이 다릅니다: {sorted(set(expected) ^ set(actual))}')
        report.problems += [
            f'{path}: 원본에서 다시 만든 내용과 다릅니다'
            for path in sorted(set(expected) & set(actual))
            if (fresh / path).read_bytes() != (bundle / path).read_bytes()
        ]


def _check_examples(loaded: Bundle, digest: str, report: Report) -> None:
    examples = loaded.path / EXAMPLES_DIR
    release = examples.joinpath('release.json').read_bytes()
    policy = ReleasePolicy(
        mode='test',
        trusted_keys=[{'key_id': RELEASE_KEY, 'key': RELEASE_KEY}],
        contract_sha256=digest,
        platform=read_json(examples / 'release.json')['linux_platform'],
    )
    good = read_json(examples / 'release.sig')
    bad = read_json(examples / 'release.tampered.sig')
    if failures := check_release(release, good, policy, loaded.keys, loaded.schemas):
        report.problems.append(f'release.json·release.sig가 이 묶음 digest로 통과하지 않습니다: {sorted(failures)}')
    if check_release(release, bad, policy, loaded.keys, loaded.schemas) != {'signature'}:
        report.problems.append('release.tampered.sig가 서명 검사에서만 거절되지 않습니다')


def check(bundle: Path, *, regenerate: bool = True) -> Report:
    """묶음 전체 검사: SHA256SUMS, 원본 재생성 일치, 릴리스 예시, 모든 벡터, 결정적 tar."""
    report = Report()
    _check_layout(bundle, report)
    report.contract_sha256 = contract_sha256(bundle)
    try:
        if regenerate:
            _check_generated(bundle, report)
        _check_contents(bundle, report)
    except (ValueError, KeyError, OSError) as error:
        report.problems.append(f'묶음을 읽을 수 없습니다: {error!r}')
    return report


def _check_contents(bundle: Path, report: Report) -> None:
    loaded = Bundle.load(bundle)
    _check_examples(loaded, report.contract_sha256, report)
    seen: set[str] = set()
    for kind in VECTOR_FILES:
        document = read_json(bundle / f'vectors/{kind}.json')
        for vector in document['vectors']:
            if vector['id'] in seen or vector['kind'] != kind:
                report.problems.append(f'{vector["id"]}: id 중복이나 kind 불일치')
            seen.add(vector['id'])
            report.counts[f'{kind}/{vector["enforced_by"]}'] = (
                report.counts.get(f'{kind}/{vector["enforced_by"]}', 0) + 1
            )
            report.problems += [f'{vector["id"]}: {problem}' for problem in run_vector(loaded, vector)]
    if build_archive(bundle) != build_archive(bundle):
        report.problems.append('tar를 두 번 만든 바이트가 다릅니다')
