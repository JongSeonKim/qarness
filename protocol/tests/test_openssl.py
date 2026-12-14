import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from qarness_release.anchors import spki_sha256
from qarness_release.canonical import manifest_sha256, parse_json

from tools.release_sign import main as sign_main

_HOST_VERIFY = """\
set -eu
openssl pkey -pubin -in trusted.pem -outform DER -out trusted.der
test "$(openssl dgst -sha256 -r trusted.der | cut -d ' ' -f 1)" = "$TRUSTED_SPKI_SHA256"
test "$(jq -er '.key_id' release.sig)" = "$TRUSTED_KEY_ID"
sig=$(jq -er '.signature | select(test("^[A-Za-z0-9_-]{86}$"))' release.sig)
printf '%s==' "$sig" | tr '_-' '/+' | openssl base64 -d -A -out release.sig.bin
openssl pkeyutl -verify -pubin -inkey trusted.pem -rawin -in release.json -sigfile release.sig.bin
test "$(openssl dgst -sha256 -r release.json | cut -d ' ' -f 1)" = "$APPROVED_MANIFEST_SHA256"
"""


def _is_openssl3(path: str) -> bool:
    result = subprocess.run([path, "version"], capture_output=True, text=True, check=False)  # noqa: S603
    return result.returncode == 0 and result.stdout.startswith("OpenSSL 3.")


def _find_openssl3() -> str | None:
    openssl = shutil.which("openssl")
    if openssl is not None and _is_openssl3(openssl):
        return openssl

    brew = shutil.which("brew")
    if sys.platform == "darwin" and brew is not None:
        prefix = subprocess.run(  # noqa: S603
            [brew, "--prefix", "openssl@3"], capture_output=True, text=True, check=False
        )
        if prefix.returncode == 0:
            candidate = Path(prefix.stdout.strip()) / "bin" / "openssl"
            if candidate.is_file() and _is_openssl3(str(candidate)):
                return str(candidate)
    return None


def test_host_openssl3_verifies_release_and_rejects_tampering(tmp_path: Path) -> None:
    openssl = _find_openssl3()
    if openssl is None or shutil.which("jq") is None:
        message = "host verification requires OpenSSL 3 and jq"
        if os.environ.get("QARNESS_REQUIRE_OPENSSL3") == "1":
            pytest.fail(message)
        pytest.skip(message)

    key = Ed25519PrivateKey.generate()
    key_file = tmp_path / "signing-key"
    key_file.write_bytes(key.private_bytes_raw())
    public_key = key.public_key()
    (tmp_path / "trusted.pem").write_bytes(
        public_key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )
    manifest = tmp_path / "release.json"
    manifest.write_bytes(b'{ "value": 1.0, "channel": "test" }\n')
    assert (
        sign_main(
            [
                "--manifest",
                str(manifest),
                "--key-file",
                str(key_file),
                "--key-id",
                "test-openssl",
                "--out",
                str(tmp_path / "release.sig"),
            ]
        )
        == 0
    )
    raw = manifest.read_bytes()
    env = os.environ | {
        "PATH": str(Path(openssl).parent)
        + os.pathsep
        + os.defpath
        + os.pathsep
        + os.getenv("PATH", ""),
        "TRUSTED_SPKI_SHA256": spki_sha256(public_key),
        "TRUSTED_KEY_ID": "test-openssl",
        "APPROVED_MANIFEST_SHA256": manifest_sha256(parse_json(raw)),
    }
    script = tmp_path / "verify.sh"
    script.write_text(_HOST_VERIFY, encoding="utf-8")
    command = ["/bin/sh", str(script)]
    result = subprocess.run(  # noqa: S603
        command, cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr

    tampered = raw.replace(b'"value":1', b'"value":2')
    assert tampered != raw
    manifest.write_bytes(tampered)
    result = subprocess.run(  # noqa: S603
        command, cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert "signature verification failure" in result.stdout.lower()
