import hashlib
import json

from typing import TYPE_CHECKING

import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

from deploy.daemon.release_sign import main as sign_main
from qarness_daemon.cli import main
from qarness_release.anchors import spki_sha256

if TYPE_CHECKING:
    from pathlib import Path


pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ('pem', 'source_name'),
    [(False, 'input.json'), (True, 'release.json')],
    ids=['raw-seed', 'pkcs8-pem'],
)
def test_sign_then_verify_from_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], source_name: str, *, pem: bool
) -> None:
    """Sign with either supported key format and verify through the runner CLI."""
    key = Ed25519PrivateKey.generate()
    key_file = tmp_path / 'key'
    key_file.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()) if pem else key.private_bytes_raw()
    )
    source = tmp_path / source_name
    source.write_bytes(b'{\n "value": 1.0, "channel": "test"\n}\n')
    sig = tmp_path / 'release.sig'
    anchors = tmp_path / 'anchors.json'
    public_key = key.public_key()
    entry = {
        'key_id': 'test-cli',
        'public_key_pem': public_key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode('ascii'),
        'spki_sha256': spki_sha256(public_key),
    }
    anchors.write_text(json.dumps({'keys': [entry]}), encoding='utf-8')
    assert (
        sign_main([
            '--manifest',
            str(source),
            '--key-file',
            str(key_file),
            '--key-id',
            'test-cli',
            '--out',
            str(sig),
        ])
        == 0
    )

    manifest = tmp_path / 'release.json'
    assert manifest.read_bytes() == b'{"channel":"test","value":1}'
    args = [
        'release',
        'verify',
        '--manifest',
        str(manifest),
        '--signature',
        str(sig),
        '--anchors',
        str(anchors),
        '--channel',
        'test',
    ]
    assert main(args) == 0
    result = capsys.readouterr()
    expected = hashlib.sha256(b'{"channel":"test","value":1}').hexdigest()
    assert result.out == f'verified {expected}\n'
    assert not result.err

    assert main([*args, '--expect-manifest-sha256', expected]) == 0
    assert capsys.readouterr().out == f'verified {expected}\n'
    assert main([*args, '--expect-manifest-sha256', '0' * 64]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert result.err.startswith('error MANIFEST_NOT_APPROVED: ')
    with pytest.raises(SystemExit):
        main([*args, '--expect-manifest-sha256', expected.upper()])
    capsys.readouterr()

    manifest.write_bytes(b'{"channel":"test","value":2}')
    assert main(args) == 1
    result = capsys.readouterr()
    assert not result.out
    assert result.err == 'error SIGNATURE_INVALID: release signature is invalid\n'

    manifest.write_bytes(b'{"channel":"test","value":1}\n')
    assert main(args) == 1
    result = capsys.readouterr()
    assert not result.out
    assert result.err.startswith('error NON_CANONICAL: ')


def test_signer_refuses_test_key_for_production(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Reject a test signing key for a production release."""
    sig = tmp_path / 'release.sig'
    assert (
        sign_main([
            '--manifest',
            str(tmp_path / 'release.json'),
            '--key-file',
            str(tmp_path / 'unused-key'),
            '--key-id',
            'test-build',
            '--out',
            str(sig),
            '--channel',
            'production',
        ])
        == 1
    )
    result = capsys.readouterr()
    assert not result.out
    assert result.err == 'error TEST_KEY_IN_PRODUCTION: production forbids test keys\n'
    assert not sig.exists()


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    """Print the runner distribution version through the CLI."""
    with pytest.raises(SystemExit) as caught:
        main(['--version'])
    assert caught.value.code == 0
    assert capsys.readouterr().out.startswith('qarness-runner ')
