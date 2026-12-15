import json
import shutil
import subprocess

from hashlib import sha256
from typing import TYPE_CHECKING

import pytest

from deploy.daemon.vault_blocks import COPIES, check

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


@pytest.fixture
def copies(tmp_path: Path) -> Path:
    """Use copies under an isolated development checkout path."""
    return shutil.copytree(COPIES, tmp_path / 'daemon/tests/e01')


@pytest.mark.parametrize(
    ('change', 'diagnostic'),
    [
        ('changed', 'path_pull.sh: SHA-256 mismatch'),
        ('missing', 'missing scripts: path_pull.sh'),
        ('unrecorded', 'Unexpected scripts: unrecorded'),
    ],
)
def test_check_rejects_copy_drift(
    copies: Path, capsys: pytest.CaptureFixture[str], change: str, diagnostic: str
) -> None:
    """Fail when a tracked upstream copy or its recorded coverage changes."""
    script = copies / 'path_pull.sh'
    match change:
        case 'changed':
            script.write_bytes(script.read_bytes() + b'\n')
        case 'missing':
            script.unlink()
        case _:
            shutil.copyfile(script, copies / 'unrecorded')

    assert check(copies) == 1
    assert diagnostic in capsys.readouterr().err


@pytest.mark.parametrize('name', ['host_verify.sh', 'path_pull.sh', 'socket_run.sh', 'extra.sh'])
def test_check_requires_all_and_only_the_original_blocks(
    copies: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """Reject missing or duplicate copies even when the record was changed along with them."""
    record = copies / 'SOURCE.json'
    source = json.loads(record.read_bytes())
    if name == 'extra.sh':
        shutil.copyfile(copies / 'path_pull.sh', copies / name)
        source['files'][name] = source['files']['path_pull.sh']
        diagnostic = 'Unexpected scripts: extra.sh'
    else:
        (copies / name).unlink()
        del source['files'][name]
        diagnostic = f'missing scripts: {name}'
    record.write_text(json.dumps(source), encoding='utf-8')

    assert check(copies) == 1
    errors = capsys.readouterr().err
    assert 'SOURCE.json: ' in errors
    assert diagnostic in errors


@pytest.mark.parametrize(
    ('field', 'value', 'diagnostic'),
    [
        ('repository', 'example/other', 'invalid E01 planning repository or source path'),
        ('path', 'other.md', 'invalid E01 planning repository or source path'),
        ('commit', '0' * 40, 'nonzero 40-digit hexadecimal SHA'),
        ('commit', 'g' * 40, 'nonzero 40-digit hexadecimal SHA'),
    ],
)
def test_check_rejects_invalid_source(
    copies: Path, capsys: pytest.CaptureFixture[str], field: str, value: str, diagnostic: str
) -> None:
    """Reject invalid planning provenance even when all script hashes match."""
    record = copies / 'SOURCE.json'
    source = json.loads(record.read_bytes())
    source[field] = value
    record.write_text(json.dumps(source), encoding='utf-8')

    assert check(copies) == 1
    assert diagnostic in capsys.readouterr().err


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()


@pytest.mark.parametrize('base_has_record', [False, True], ids=['first-record', 'existing-record'])
def test_check_compares_hash_updates_to_ci_base(
    tmp_path: Path, copies: Path, capsys: pytest.CaptureFixture[str], *, base_has_record: bool
) -> None:
    """Require new planning provenance for new hashes once the base has a source record."""
    _git(tmp_path, 'init', '-q')
    if base_has_record:
        _git(tmp_path, 'add', 'daemon/tests/e01/SOURCE.json')
    _git(
        tmp_path,
        '-c',
        'user.name=CI test',
        '-c',
        'user.email=ci@example.invalid',
        'commit',
        '-qm',
        'Base',
        '--allow-empty',
    )
    base_sha = _git(tmp_path, 'rev-parse', 'HEAD')
    assert check(copies, base_sha=base_sha) == 0
    record = copies / 'SOURCE.json'
    source = json.loads(record.read_bytes())
    script = copies / 'path_pull.sh'
    changed = script.read_bytes() + b'\n'
    script.write_bytes(changed)
    source['files'][script.name] = sha256(changed).hexdigest()
    source['commit'] = source['commit'].upper()
    record.write_text(json.dumps(source), encoding='utf-8')

    assert check(copies, base_sha=base_sha) == int(base_has_record)
    if base_has_record:
        assert 'source hashes changed without a new planning source commit' in capsys.readouterr().err
        source['commit'] = '1' * 40
        record.write_text(json.dumps(source), encoding='utf-8')
        assert check(copies, base_sha=base_sha) == 0
