import os
import shutil
import subprocess
import sys

from pathlib import Path

import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from deploy.daemon.release_sign import main as sign_main
from qarness_release.anchors import spki_sha256
from qarness_release.canonical import manifest_sha256, parse_json

pytestmark = pytest.mark.integration


_HOST_VERIFY = (Path(__file__).resolve().parents[2] / 'daemon/tests/e01/host_verify.sh').read_text(encoding='utf-8')
_VERSION_ERROR = 'OpenSSL 3을 확인할 수 없습니다.'


def _is_openssl3(path: str) -> bool:
    result = subprocess.run([path, 'version'], capture_output=True, text=True, check=False)
    return result.returncode == 0 and result.stdout.startswith('OpenSSL 3.')


def _find_openssl3() -> str | None:
    openssl = shutil.which('openssl')
    if openssl is not None and _is_openssl3(openssl):
        return openssl

    brew = shutil.which('brew')
    if sys.platform == 'darwin' and brew is not None:
        prefix = subprocess.run([brew, '--prefix', 'openssl@3'], capture_output=True, text=True, check=False)
        if prefix.returncode == 0:
            candidate = Path(prefix.stdout.strip()) / 'bin' / 'openssl'
            if candidate.is_file() and _is_openssl3(str(candidate)):
                return str(candidate)
    return None


def test_host_openssl3_verifies_release_and_rejects_tampering(tmp_path: Path) -> None:
    """Verify a signed manifest with the E01 script and reject modified bytes."""
    openssl = _find_openssl3()
    if openssl is None or shutil.which('jq') is None:
        message = 'host verification requires OpenSSL 3 and jq'
        if os.environ.get('QARNESS_REQUIRE_OPENSSL3') == '1':
            pytest.fail(message)
        pytest.skip(message)

    key = Ed25519PrivateKey.generate()
    key_file = tmp_path / 'signing-key'
    key_file.write_bytes(key.private_bytes_raw())
    public_key = key.public_key()
    (tmp_path / 'trusted.pem').write_bytes(public_key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    manifest = tmp_path / 'release.json'
    manifest.write_bytes(b'{ "value": 1.0, "channel": "test" }\n')
    assert (
        sign_main([
            '--manifest',
            str(manifest),
            '--key-file',
            str(key_file),
            '--key-id',
            'test-openssl',
            '--out',
            str(tmp_path / 'release.sig'),
        ])
        == 0
    )
    raw = manifest.read_bytes()
    env = os.environ | {
        'OPENSSL': openssl,
        'TRUSTED_SPKI_SHA256': spki_sha256(public_key),
        'TRUSTED_KEY_ID': 'test-openssl',
        'APPROVED_MANIFEST_SHA256': manifest_sha256(parse_json(raw)),
    }
    script = tmp_path / 'verify.sh'
    script.write_text(_HOST_VERIFY, encoding='utf-8')
    command = ['/bin/sh', str(script)]
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr

    tampered = raw.replace(b'"value":1', b'"value":2')
    assert tampered != raw
    manifest.write_bytes(tampered)
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert 'signature verification failure' in result.stdout.lower()


@pytest.mark.parametrize(
    'version_output',
    ['LibreSSL 3.3.6', 'OpenSSL 1.1.1w  11 Sep 2023', None],
    ids=['libressl', 'openssl-1.1', 'version-fails'],
)
def test_host_script_stops_before_reading_keys_without_openssl3(tmp_path: Path, version_output: str | None) -> None:
    """Stop host verification before key access when OpenSSL 3 is unavailable."""
    calls = tmp_path / 'calls.log'
    fake = tmp_path / 'fake-openssl'
    body = f'echo "$1" >> "{calls}"\n'
    if version_output is None:
        body += 'exit 1\n'
    else:
        body += f'[ "$1" = version ] && echo "{version_output}"\nexit 0\n'
    fake.write_text('#!/bin/sh\n' + body, encoding='utf-8')
    fake.chmod(0o755)
    script = tmp_path / 'verify.sh'
    script.write_text(_HOST_VERIFY, encoding='utf-8')

    result = subprocess.run(
        ['/bin/sh', str(script)],
        cwd=tmp_path,
        env=os.environ | {'OPENSSL': str(fake)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert _VERSION_ERROR in result.stderr
    assert calls.read_text(encoding='utf-8').split() == ['version']
