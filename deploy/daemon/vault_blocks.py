"""Check the E01 install scripts against the recorded upstream block hashes."""

import argparse
import re
import subprocess
import sys

from hashlib import sha256
from pathlib import Path
from typing import cast

from qarness_protocol.canonical import parse_json

SOURCE_RECORD = 'daemon/tests/e01/SOURCE.json'
COPIES = (Path(__file__).resolve().parents[2] / SOURCE_RECORD).parent
REQUIRED_SCRIPTS = {'host_verify.sh', 'path_pull.sh', 'socket_run.sh'}
PLANNING_REPOSITORY = 'JongSeonKim/qarness-bmad'
PLANNING_PATH = (
    'Project/initiative-qarness-web-daemon/tickets/epic-daemon-connection-readiness/'
    'arch-epic-daemon-connection-readiness/arch-epic-daemon-connection-readiness.md'
)


def _require_scripts(names: set[str], description: str) -> None:
    if names != REQUIRED_SCRIPTS:
        missing = ', '.join(sorted(REQUIRED_SCRIPTS - names)) or '(none)'
        unexpected = ', '.join(sorted(names - REQUIRED_SCRIPTS)) or '(none)'
        raise ValueError(f'{description}: missing scripts: {missing}. Unexpected scripts: {unexpected}.')


def _source(data: bytes) -> tuple[str, dict[str, str]]:
    source = parse_json(data)
    if not isinstance(source, dict):
        raise TypeError('SOURCE.json must be a JSON object')
    if source.get('repository') != PLANNING_REPOSITORY or source.get('path') != PLANNING_PATH:
        raise ValueError('invalid E01 planning repository or source path')
    commit = source.get('commit')
    if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-fA-F]{40}', commit) or commit == '0' * 40:
        raise ValueError('E01 source commit must be a nonzero 40-digit hexadecimal SHA')
    hashes = source.get('files')
    if not isinstance(hashes, dict):
        raise TypeError('SOURCE.json files must be an object')
    _require_scripts(set(hashes), 'SOURCE.json')
    for name, digest in hashes.items():
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError(f'{name}: invalid recorded SHA-256')
    return commit.lower(), cast('dict[str, str]', hashes)


def _previous_source(copies: Path, base_sha: str) -> tuple[str, dict[str, str]] | None:
    if not re.fullmatch(r'[0-9a-f]{40}', base_sha) or base_sha == '0' * 40:
        raise ValueError('CI comparison base must be a nonzero commit SHA')
    shallow = subprocess.check_output(['git', 'rev-parse', '--is-shallow-repository'], cwd=copies)
    if shallow.strip() != b'false':
        raise ValueError('complete Git history is required to verify E01 source provenance')
    entry = subprocess.check_output(
        ['git', 'ls-tree', '--full-tree', '--name-only', f'{base_sha}^{{commit}}', '--', SOURCE_RECORD], cwd=copies
    )
    if not entry:
        history = subprocess.check_output(
            ['git', 'log', '--full-history', '-1', '--format=%H', base_sha, '--', f':(top){SOURCE_RECORD}'],
            cwd=copies,
        )
        if history.strip():
            raise ValueError('E01 source record existed in the comparison history but is missing from the base')
        return None
    return _source(subprocess.check_output(['git', 'show', f'{base_sha}:{SOURCE_RECORD}'], cwd=copies))


def check(copies: Path, *, base_sha: str | None = None) -> int:
    """Verify the source record, the three exact scripts, and any CI predecessor."""
    try:
        record = copies / 'SOURCE.json'
        if record.is_symlink():
            raise ValueError('SOURCE.json must be a regular file')
        commit, hashes = _source(record.read_bytes())
        scripts = {path.name: path for path in copies.iterdir() if path.name != record.name}
        _require_scripts(set(scripts), 'E01 copies')
        if base_sha is not None:
            previous = _previous_source(copies, base_sha)
            if previous is not None and previous[0] == commit and previous[1] != hashes:
                raise ValueError('E01 source hashes changed without a new planning source commit')
        print(f'E01 source {PLANNING_REPOSITORY}@{commit}:{PLANNING_PATH}')
        for name, expected in hashes.items():
            script = scripts[name]
            if script.is_symlink() or not script.is_file():
                raise ValueError(f'{name}: E01 script must be a regular file')
            actual = sha256(script.read_bytes()).hexdigest()
            if actual != expected:
                raise ValueError(f'{name}: SHA-256 mismatch (expected {expected}, got {actual})')
            print(f'OK {name}')
    except (ValueError, TypeError, OSError, subprocess.CalledProcessError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-sha', help='Compare the record with this development commit')
    raise SystemExit(check(COPIES, base_sha=parser.parse_args().base_sha))
