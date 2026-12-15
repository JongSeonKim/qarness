"""Diff the E01 install fixtures against the supplied architecture document."""

import argparse
import difflib
import re
import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = {
    b'openssl_version=$("$OPENSSL" version)': 'daemon/tests/e01/host_verify.sh',
    b'docker buildx imagetools inspect --raw "$ref"': 'daemon/tests/e01/path_pull.sh',
    b'qarness_socket_probe()': 'daemon/tests/e01/socket_run.sh',
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path, help='E01 architecture Markdown file')
    args = parser.parse_args()
    blocks = re.findall(
        rb'^```sh\n(.*?)^```$',
        args.spec.read_bytes(),
        re.MULTILINE | re.DOTALL,
    )
    failed = False
    for marker, filename in FIXTURES.items():
        matching = [block for block in blocks if marker in block]
        if len(matching) != 1:
            print(f'{filename}: expected one matching vault block, found {len(matching)}')
            failed = True
            continue
        expected = matching[0]
        actual = (ROOT / filename).read_bytes()
        if actual.startswith(b'# E01 '):
            actual = actual.partition(b'\n')[2]
        if expected == actual:
            print(f'OK {filename}')
            continue
        failed = True
        sys.stdout.buffer.writelines(
            difflib.diff_bytes(
                difflib.unified_diff,
                expected.splitlines(keepends=True),
                actual.splitlines(keepends=True),
                fromfile=b'E01',
                tofile=filename.encode(),
            )
        )
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
