import hashlib
import json

from typing import TYPE_CHECKING

import pytest

from protocol.contracts.tooling.bundle import DEFAULT_BUNDLE
from qarness_daemon.cli import main
from qarness_protocol.canonical import canonical_bytes
from qarness_protocol.release import CONTRACT_SHA256

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


def test_verify_release_requires_approved_hash(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Only the independently approved manifest bytes pass the runner's verify command."""
    manifest = tmp_path / 'release.json'
    fixture = json.loads((DEFAULT_BUNDLE / 'vectors/fixtures.json').read_bytes())['release']['release']
    raw = canonical_bytes(fixture | {'contract_sha256': CONTRACT_SHA256})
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


def test_verify_release_rejects_an_approved_schema_violation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject the E05 unsupported-platform vector even with its exact approved hash."""
    vectors = json.loads((DEFAULT_BUNDLE / 'vectors/schema.json').read_bytes())
    (payload,) = [
        payload
        for name, accepted, payload in vectors
        if name == 'Release' and not accepted and payload['linux_platform'] == 'linux/x86_64'
    ]
    raw = canonical_bytes(payload | {'contract_sha256': CONTRACT_SHA256})
    manifest = tmp_path / 'release.json'
    manifest.write_bytes(raw)
    assert (
        main([
            'release',
            'verify',
            '--manifest',
            str(manifest),
            '--channel',
            'test',
            '--expect-manifest-sha256',
            hashlib.sha256(raw).hexdigest(),
        ])
        == 1
    )
    assert capsys.readouterr().err.startswith('error MALFORMED: ')


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    """Print the runner distribution version through the CLI."""
    with pytest.raises(SystemExit) as caught:
        main(['--version'])
    assert caught.value.code == 0
    assert capsys.readouterr().out.startswith('qarness-runner ')
