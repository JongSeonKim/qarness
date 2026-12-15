"""Check the E01 install scripts against the recorded upstream block hashes."""

import argparse
import json
import sys

from hashlib import sha256
from pathlib import Path

COPIES = Path(__file__).resolve().parents[2] / 'daemon/tests/e01'


def check(copies: Path) -> int:
    """Report missing or altered copies without accessing the planning repository."""
    source = json.loads((copies / 'SOURCE.json').read_bytes())
    print(f'E01 source {source["repository"]}@{source["commit"]}:{source["path"]}')
    hashes: dict[str, str] = source['files']
    unrecorded = sorted(path.name for path in copies.glob('*.sh') if path.name not in hashes)
    failed = bool(unrecorded)
    for name in unrecorded:
        print(f'{name}: source SHA-256 is missing', file=sys.stderr)
    for name, expected in hashes.items():
        try:
            actual = sha256((copies / name).read_bytes()).hexdigest()
        except OSError as error:
            print(f'{name}: could not read copy ({error.strerror})', file=sys.stderr)
            failed = True
            continue
        if actual != expected:
            print(f'{name}: SHA-256 mismatch (expected {expected}, got {actual})', file=sys.stderr)
            failed = True
        else:
            print(f'OK {name}')
    return int(failed)


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    raise SystemExit(check(COPIES))
