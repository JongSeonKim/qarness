"""Verify controller shards and snapshot their timings for the next CI run."""

import base64
import json
import os
import zlib

from datetime import datetime, timedelta
from pathlib import Path

TIMINGS = Path('.ci-controller-timings.json')


def verify_reports(directory: Path) -> None:
    """Require disjoint completed tests whose union equals the full collection."""
    collection: set[str] | None = None
    completed: dict[str, float] = {}
    files = sorted(directory.glob('shard-*.json'))
    if [file.name for file in files] != ['shard-0.json', 'shard-1.json']:
        raise ValueError('Expected successful reports from both controller shards')
    for file in files:
        report = json.loads(file.read_text(encoding='utf-8'))
        ids = set(report['collected'])
        if len(ids) != len(report['collected']) or (collection is not None and ids != collection):
            raise ValueError('Controller shards disagree on the full collection')
        collection = ids
        timings = report['completed']
        if not timings or completed.keys() & timings.keys():
            raise ValueError('Controller shards are empty or ran duplicate tests')
        completed.update(timings)

    if completed.keys() != collection:
        raise ValueError(
            f'Controller shard coverage mismatch ({len(completed)} completed, {len(collection or ())} collected)'
        )
    print(f'Controller shards completed all {len(completed)} collected tests exactly once')
    TIMINGS.write_text(
        json.dumps({'recorded_at': datetime.now().astimezone().isoformat(), 'tests': completed}), encoding='utf-8'
    )


def timing_snapshot() -> str:
    """Return one bounded, immutable timing input, or use the cold partition."""
    try:
        cache = json.loads(TIMINGS.read_text(encoding='utf-8'))
        recorded = datetime.fromisoformat(cache['recorded_at'])
        if not timedelta() <= datetime.now().astimezone() - recorded <= timedelta(days=7):
            return ''
        snapshot = base64.b64encode(zlib.compress(json.dumps(cache['tests']).encode())).decode('ascii')
    except (OSError, KeyError, ValueError, TypeError) as _error:
        return ''
    return snapshot if len(snapshot) <= 60_000 else ''


if __name__ == '__main__':
    with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as output:
        print(f'timings={timing_snapshot()}', file=output)
