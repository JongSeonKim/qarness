import shutil

from typing import TYPE_CHECKING

import pytest

from deploy.daemon.vault_blocks import COPIES, check

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('change', 'diagnostic'),
    [
        ('changed', 'path_pull.sh: SHA-256 mismatch'),
        ('missing', 'path_pull.sh: could not read copy'),
        ('unrecorded', 'unrecorded.sh: source SHA-256 is missing'),
    ],
)
def test_check_rejects_copy_drift(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str, diagnostic: str
) -> None:
    """Fail when a tracked upstream copy or its recorded coverage changes."""
    copies = tmp_path / 'e01'
    shutil.copytree(COPIES, copies)
    script = copies / 'path_pull.sh'
    match change:
        case 'changed':
            script.write_bytes(script.read_bytes() + b'\n')
        case 'missing':
            script.unlink()
        case _:
            (copies / 'unrecorded.sh').touch()

    assert check(copies) == 1
    assert diagnostic in capsys.readouterr().err
