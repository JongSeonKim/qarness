"""Command-line entry point for qarness-runner."""

import argparse
import json
import re
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Never, cast

from qarness_exec.engine import Engine, EngineError
from qarness_exec.selftest import check_worker
from qarness_release.anchors import CHANNELS, Channel, load_anchors
from qarness_release.errors import ErrorCode, ReleaseError
from qarness_release.signature import parse_signature, verify

from .startup import StartupError, check_images, inspect_self, read_approved_metadata, start
from .trust import ReleaseApproval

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


class _DaemonParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ReleaseError(ErrorCode.TRUST_CONFIG_INVALID, "invalid or missing daemon arguments")


def _approval(args: argparse.Namespace) -> ReleaseApproval:
    return ReleaseApproval(
        args.anchors,
        args.channel,
        args.expect_key_id,
        args.expect_spki_sha256,
        args.expect_manifest_sha256,
    )


def _selftest(start_parser: argparse.ArgumentParser) -> int:
    engine = Engine.from_env()
    engine.ping()
    own = inspect_self(engine)
    raw = own.get("Args")
    if (
        not isinstance(raw, list)
        or raw[:2] != ["daemon", "start"]
        or not all(isinstance(arg, str) for arg in cast("list[object]", raw))
    ):
        raise ReleaseError(
            ErrorCode.TRUST_CONFIG_INVALID, "running daemon startup arguments are unavailable"
        )
    args = start_parser.parse_args(cast("list[str]", raw)[2:])
    release = check_images(engine, read_approved_metadata(_approval(args)), own)
    status = 0
    for role in ("tc", "review"):
        result: dict[str, object] = {"role": role, "ok": True}
        try:
            check_worker(
                engine, release.container_id, role, release.refs[role], release.image_ids[role]
            )
        except EngineError as error:
            status = 1
            result.update(ok=False, code=error.code, message=str(error))
        print(json.dumps(result), flush=True)
    return status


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

    daemon = commands.add_parser("daemon", help="Run or check the daemon.")
    daemon_commands = daemon.add_subparsers(
        dest="daemon_command", required=True, parser_class=_DaemonParser
    )
    start_parser = daemon_commands.add_parser(
        "start", help="Verify the installation and start.", allow_abbrev=False
    )
    start_parser.add_argument("--origin", required=True)
    start_parser.add_argument("--host-os", required=True)
    start_parser.add_argument("--runtime", required=True)
    start_parser.add_argument("--anchors", required=True, type=Path)
    start_parser.add_argument("--channel", required=True, choices=CHANNELS)
    start_parser.add_argument("--expect-key-id", required=True)
    start_parser.add_argument("--expect-spki-sha256", required=True, type=_sha256_hex)
    start_parser.add_argument("--expect-manifest-sha256", required=True, type=_sha256_hex)
    daemon_commands.add_parser("selftest", help="Check local worker execution and isolation.")

    try:
        args = parser.parse_args(argv)
        if args.command == "release":
            return _verify_release(
                args.manifest,
                args.signature,
                args.anchors,
                args.channel,
                args.expect_manifest_sha256,
            )
        if args.command == "daemon":
            if args.daemon_command == "selftest":
                return _selftest(start_parser)
            start(args.origin, args.host_os, args.runtime, _approval(args))
    except (EngineError, ReleaseError, StartupError) as error:
        print(f"error {error.code}: {error}", file=sys.stderr)
        return 1
    return 0
