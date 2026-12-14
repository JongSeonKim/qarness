"""Diff the E01 install fixtures against the vault, without editing either."""

import argparse
import difflib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E01 = Path(
    "tickets/epic-daemon-connection-readiness/arch-epic-daemon-connection-readiness/"
    "arch-epic-daemon-connection-readiness.md"
)
VAULT_PROJECT = Path("Project/initiative-qarness-web-daemon")
VAULT_REVISION = "fe40046"
FIXTURES = {
    b'openssl_version=$("$OPENSSL" version)': "tests/release/host_verify.sh",
    b'docker buildx imagetools inspect --raw "$ref"': "tests/install/path_pull.sh",
    b"qarness_socket_probe()": "tests/install/socket_run.sh",
}


def read_architecture(path: Path, revision: str | None) -> bytes:
    if revision is None:
        if path.is_dir():
            project = path / VAULT_PROJECT
            path = (project if project.is_dir() else path) / E01
        return path.read_bytes()
    return subprocess.check_output(  # noqa: S603
        ["git", "-C", str(path), "show", f"{revision}:{VAULT_PROJECT / E01}"],  # noqa: S607
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path, help="Vault root, project directory, or E01 Markdown")
    parser.add_argument(
        "--revision", help=f"Read the vault Git revision (default: {VAULT_REVISION})"
    )
    args = parser.parse_args()
    revision = args.revision
    if revision is None and (args.vault / ".git").exists():
        revision = VAULT_REVISION
    blocks = re.findall(
        rb"^\x60\x60\x60sh\n(.*?)^\x60\x60\x60$",
        read_architecture(args.vault, revision),
        re.M | re.S,
    )
    failed = False
    for marker, filename in FIXTURES.items():
        matching = [block for block in blocks if marker in block]
        if len(matching) != 1:
            print(f"{filename}: expected one matching vault block, found {len(matching)}")
            failed = True
            continue
        expected = matching[0]
        actual = (ROOT / filename).read_bytes()
        if filename == "tests/release/host_verify.sh" and actual.startswith(b"# "):
            actual = actual.partition(b"\n")[2]
        if expected == actual:
            print(f"OK {filename}")
            continue
        failed = True
        sys.stdout.buffer.writelines(
            difflib.diff_bytes(
                difflib.unified_diff,
                expected.splitlines(keepends=True),
                actual.splitlines(keepends=True),
                fromfile=b"E01",
                tofile=filename.encode(),
            )
        )
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
