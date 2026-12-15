import hashlib

from typing import TYPE_CHECKING

import pytest

from qarness_daemon.cli import main
from qarness_protocol.canonical import canonical_bytes

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


def test_verify_release_requires_approved_hash(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Only the independently approved manifest bytes pass the runner's verify command."""
    images = {
        role: f'ghcr.io/jongseonkim/qarness-runner/test/{role}@sha256:{digit * 64}'
        for role, digit in zip(('daemon', 'tc', 'review'), '123', strict=True)
    }
    manifest = tmp_path / 'release.json'
    raw = canonical_bytes({'channel': 'test', 'images': images})
    manifest.write_bytes(raw)
    expected = hashlib.sha256(raw).hexdigest()
    args = ['release', 'verify', '--manifest', str(manifest), '--channel', 'test']
    with pytest.raises(SystemExit):
        main(args)
    capsys.readouterr()

    args += ['--expect-manifest-sha256', expected]
    assert main(args) == 0
    assert capsys.readouterr().out == f'verified {expected}\n'

    manifest.write_bytes(raw + b'\n')
    assert main(args) == 1
    assert capsys.readouterr().err.startswith('error MANIFEST_NOT_APPROVED: ')


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    """Print the runner distribution version through the CLI."""
    with pytest.raises(SystemExit) as caught:
        main(['--version'])
    assert caught.value.code == 0
    assert capsys.readouterr().out.startswith('qarness-runner ')
