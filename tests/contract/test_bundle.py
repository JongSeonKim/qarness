"""대몬 계약 묶음이 스스로 일관되고, 변조와 비결정적 빌드를 잡아내는지 확인한다."""

import copy
import gzip
import io
import shutil
import tarfile

from typing import TYPE_CHECKING

import pytest

from contracts.tooling.bundle import build_archive, check, files, render_sums
from contracts.tooling.common import BUNDLE_DIR, SUMS_NAME, UNLISTED, read_json, sha256_hex
from contracts.tooling.reference import Bundle, run_vector

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.contract

_KINDS = ['schema', 'canonical', 'signature', 'release', 'manifest', 'release-files', 'http', 'state', 'transition']


@pytest.fixture(scope='module')
def bundle() -> Bundle:
    """커밋된 묶음을 한 번만 읽는다."""
    return Bundle.load(BUNDLE_DIR)


def test_committed_bundle_passes_full_check() -> None:
    """커밋된 묶음은 SHA256SUMS, 원본 재생성 일치, 원본 contract-tests 사례, 예시, 벡터, 결정적 tar를 통과한다."""
    report = check(BUNDLE_DIR)

    assert report.problems == []
    assert report.contract_sha256 == sha256_hex((BUNDLE_DIR / SUMS_NAME).read_bytes())


def test_one_byte_change_is_detected(tmp_path: Path) -> None:
    """벡터 파일을 1바이트만 바꿔도 SHA256SUMS 검사가 실패하고 묶음 digest가 달라진다."""
    copy_dir = tmp_path / 'bundle'
    shutil.copytree(BUNDLE_DIR, copy_dir)
    target = copy_dir / 'vectors/schema.json'
    data = bytearray(target.read_bytes())
    data[data.index(b'example_a') + 8] = ord('c')
    target.write_bytes(bytes(data))

    report = check(copy_dir, regenerate=False)

    assert any('SHA256SUMS' in problem for problem in report.problems)
    assert sha256_hex(render_sums(copy_dir)) != report.contract_sha256


def test_sums_lists_every_file_except_itself_and_signed_examples() -> None:
    """SHA256SUMS는 경로 바이트 순으로 목록 자신과 서명된 릴리스 예시를 뺀 모든 파일을 LF로 적는다."""
    lines = (BUNDLE_DIR / SUMS_NAME).read_bytes().split(b'\n')
    paths = [line.split(b'  ', 1)[1].decode() for line in lines[:-1]]

    assert lines[-1] == b''
    assert paths == sorted(paths, key=str.encode)
    assert set(paths) == set(files(BUNDLE_DIR)) - UNLISTED


def test_unlisted_file_is_detected(tmp_path: Path) -> None:
    """릴리스 예시 디렉터리에 파일을 더해도 SHA256SUMS의 예외로 인정하지 않는다."""
    copy_dir = tmp_path / 'bundle'
    shutil.copytree(BUNDLE_DIR, copy_dir)
    (copy_dir / 'release/examples/extra').touch()

    report = check(copy_dir, regenerate=False)

    assert any('SHA256SUMS 밖의 파일' in problem and 'release/examples/extra' in problem for problem in report.problems)


def test_archive_is_byte_identical_and_normalized() -> None:
    """tar.gz를 두 번 만들면 바이트가 같고, 항목은 정렬·mtime 0·uid/gid 0이며 gzip 헤더에 시각과 이름이 없다."""
    first, second = build_archive(BUNDLE_DIR), build_archive(BUNDLE_DIR)

    assert first == second
    assert first[3] == 0  # FLG: FNAME 등 선택 필드 없음
    assert first[4:8] == b'\0\0\0\0'  # MTIME
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(first))) as tar:
        members = tar.getmembers()
        names = [member.name for member in members]
        assert names == sorted(names, key=str.encode)
        assert {(m.mtime, m.uid, m.gid, m.uname, m.gname) for m in members} == {(0, 0, 0, '', '')}
        regular = {m.name: tar.extractfile(m).read() for m in members if m.isfile()}  # type: ignore[union-attr]
    assert regular == {path: (BUNDLE_DIR / path).read_bytes() for path in files(BUNDLE_DIR)}


@pytest.mark.parametrize('kind', _KINDS)
def test_checker_rejects_wrong_expectations(bundle: Bundle, kind: str) -> None:
    """참조 판정기는 기대를 뒤집은 벡터를 실패로 보고한다. 판정기가 무엇이든 통과시키지 않는다는 확인이다."""
    for vector in read_json(BUNDLE_DIR / f'vectors/{kind}.json')['vectors']:
        broken = copy.deepcopy(vector)
        if kind == 'state' and 'steps' in broken['input']:
            expect = broken['input']['steps'][-1]['expect']
        else:
            expect = broken['expect']
        if 'accept' in expect:
            expect['accept'] = not expect['accept']
        elif 'steps' in expect:
            expect['steps'] = ['unexpected']
        elif 'to' in expect:
            expect['to'] = 'unknown'
        elif 'canonical_b64' in expect:
            expect['canonical_b64'] = ''
        else:
            expect['valid'] = not expect['valid']

        assert run_vector(bundle, vector) == []
        assert run_vector(bundle, broken) != []
