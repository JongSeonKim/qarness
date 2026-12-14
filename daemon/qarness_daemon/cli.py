"""Command-line entry point for qarness-runner."""

import argparse
import sys
from importlib.metadata import version
from pathlib import Path

from qarness_release.anchors import CHANNELS, Channel, load_anchors
from qarness_release.errors import ErrorCode, ReleaseError
from qarness_release.signature import parse_signature, verify


def _verify_release(
    manifest_path: Path, signature_path: Path, anchors_path: Path, channel: Channel
) -> int:
    try:
        manifest = manifest_path.read_bytes()
        sig = parse_signature(signature_path.read_bytes())
        anchors = load_anchors(anchors_path, channel)
        result = verify(manifest, sig, anchors, channel)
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

    args = parser.parse_args(argv)
    if args.command == "release":
        return _verify_release(args.manifest, args.signature, args.anchors, args.channel)
    return 0
