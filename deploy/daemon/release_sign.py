"""Build-time signer for canonical release manifests."""

import argparse
import json
import sys
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from qarness_release._encoding import encode_base64url, parse_key_id
from qarness_release.anchors import CHANNELS, check_key_channel
from qarness_release.canonical import canonical_bytes, parse_json
from qarness_release.errors import ErrorCode, ReleaseError


def _load_key(path: Path) -> Ed25519PrivateKey:
    data = path.read_bytes()
    if len(data) == 32:
        return Ed25519PrivateKey.from_private_bytes(data)
    if data.lstrip().startswith(b"-----BEGIN PRIVATE KEY-----"):
        try:
            key = load_pem_private_key(data, password=None)
        except ValueError, TypeError, UnsupportedAlgorithm:
            raise ReleaseError(ErrorCode.MALFORMED, "invalid PKCS#8 private key") from None
        if isinstance(key, Ed25519PrivateKey):
            return key
    raise ReleaseError(ErrorCode.MALFORMED, "expected a PKCS#8 Ed25519 key or 32-byte seed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--key-file", required=True, type=Path)
    parser.add_argument("--key-id", required=True)
    parser.add_argument(
        "--out", required=True, type=Path, help="Signature path. Writes release.json beside it."
    )
    parser.add_argument("--channel", choices=CHANNELS, default="test")
    args = parser.parse_args(argv)

    try:
        key_id = parse_key_id(args.key_id)
        check_key_channel(key_id, args.channel)
        manifest_path: Path = args.manifest
        key_path: Path = args.key_file
        out_path: Path = args.out
        release_path = out_path.with_name("release.json")
        if len({out_path.resolve(), release_path.resolve(), key_path.resolve()}) != 3:
            raise ReleaseError(
                ErrorCode.MALFORMED, "signing outputs and private key need distinct paths"
            )
        manifest = canonical_bytes(parse_json(manifest_path.read_bytes()))
        key = _load_key(key_path)
        release_path.write_bytes(manifest)
        signature = key.sign(manifest)
        envelope = {"key_id": key_id, "signature": encode_base64url(signature)}
        out_path.write_text(json.dumps(envelope) + "\n", encoding="utf-8")
    except OSError:
        print(f"error {ErrorCode.MALFORMED}: could not access signing files", file=sys.stderr)
        return 1
    except ReleaseError as error:
        print(f"error {error.code}: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
