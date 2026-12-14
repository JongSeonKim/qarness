"""Command-line entry point for qarness-runner."""

import argparse
import re
import sys
from importlib.metadata import version
from pathlib import Path

from qarness_release.anchors import CHANNELS, Channel, load_anchors
from qarness_release.errors import ErrorCode, ReleaseError
from qarness_release.signature import parse_signature, verify

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def _sha256_hex(value: str) -> str:
    if _SHA256_HEX.fullmatch(value) is None:
        raise argparse.ArgumentTypeError("expected 64 lowercase hex characters")
    return value


def _verify_release(
    manifest_path: Path,
    signature_path: Path,
    anchors_path: Path,
    channel: Channel,
    expected_sha256: str | None,
) -> int:
    try:
        manifest = manifest_path.read_bytes()
        sig = parse_signature(signature_path.read_bytes())
        anchors = load_anchors(anchors_path, channel)
        result = verify(manifest, sig, anchors, channel)
        if expected_sha256 is not None and result.manifest_sha256 != expected_sha256:
            raise ReleaseError(
                ErrorCode.MANIFEST_NOT_APPROVED, "manifest hash differs from the approved hash"
            )
    except OSError:
        print(f"error {ErrorCode.MALFORMED}: could not read release files", file=sys.stderr)
        return 1
    except ReleaseError as error:
        print(f"error {error.code}: {error}", file=sys.stderr)
        return 1

    print(f"verified {result.manifest_sha256}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qarness-runner", description="qarness runner.")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version('qarness-runner')}",
    )
    commands = parser.add_subparsers(dest="command")
    release = commands.add_parser("release", help="Work with release metadata.")
    release_commands = release.add_subparsers(dest="release_command", required=True)
    verify_parser = release_commands.add_parser("verify", help="Verify a release signature.")
    verify_parser.add_argument("--manifest", required=True, type=Path)
    verify_parser.add_argument("--signature", required=True, type=Path)
    verify_parser.add_argument("--anchors", required=True, type=Path)
    verify_parser.add_argument("--channel", required=True, choices=CHANNELS)
    verify_parser.add_argument(
        "--expect-manifest-sha256",
        type=_sha256_hex,
        help="Approved manifest SHA-256; fail unless the verified manifest matches it.",
    )

    args = parser.parse_args(argv)
    if args.command == "release":
        return _verify_release(
            args.manifest,
            args.signature,
            args.anchors,
            args.channel,
            args.expect_manifest_sha256,
        )
    return 0
