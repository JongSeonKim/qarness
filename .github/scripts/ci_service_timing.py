"""Observe test-stack startup without controlling Compose or its exit status."""

import json
import os
import re
import subprocess
import sys
import time

from pathlib import Path

_PROGRESS = re.compile(
    r'(Image \S+|[0-9a-f]{12,64}|Container qarness-web-ci-\S+) '
    r'(Pulling|Pulled|Downloading|Download complete|Extracting|Pull complete|'
    r'Creating|Created|Starting|Started|Healthy)\b'
)
_CONTAINER_ACTIONS = {'create', 'start', 'health_status: healthy'}
_CONTAINER_SERVICES = {'postgres', 'seaweedfs'}


def warn() -> None:
    print('::warning title=CI timing telemetry unavailable::Could not record or report test-stack timing.')


def capture(state: Path, parent: int) -> None:
    """Read live Compose progress from a regular file, independent of Compose I/O."""
    with (
        (state / 'log').open(encoding='utf-8', errors='replace') as log,
        (state / 'progress.jsonl').open('w', encoding='utf-8', buffering=1) as output,
    ):
        partial = ''
        while True:
            finished = (state / 'status').exists() or os.getppid() != parent
            partial += log.read()
            *lines, partial = partial.split('\n')
            now = time.time()
            for line in lines:
                if match := _PROGRESS.match(line.lstrip()):
                    print(json.dumps([now, *match.groups()]), file=output)
            if finished:
                break
            time.sleep(0.05)

    # The Docker daemon retains only its newest events. Snapshot startup before
    # health checks later in the test run push the creation events out of history.
    started = (state / 'started').read_text().strip()
    returned = (state / 'returned').read_text().strip()
    events = _engine_events(started, returned)
    pending = state / 'engine.tmp'
    pending.write_text(json.dumps(events), encoding='utf-8')
    pending.replace(state / 'engine.json')


def _engine_events(start: str, returned: str) -> list[tuple[str, str, float]]:
    result = subprocess.run(
        [
            'docker',
            'events',
            '--since',
            start,
            '--until',
            returned,
            '--filter',
            'type=container',
            '--filter',
            'label=com.docker.compose.project=qarness-web-ci',
            '--format',
            '{{json .}}',
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=3,
    )
    events = []
    for line in result.stdout.splitlines():
        event = json.loads(line)
        if event['Action'] in _CONTAINER_ACTIONS:
            service = event['Actor']['Attributes']['com.docker.compose.service']
            if service in _CONTAINER_SERVICES:
                events.append((service, event['Action'], event['timeNano'] / 1e9))
    return events


def _rows(state: Path, start: float) -> list[str]:
    spans: dict[tuple[str, str], tuple[float, float]] = {}
    for line in (state / 'progress.jsonl').read_text().splitlines():
        at, resource, action = json.loads(line)
        # Group layer updates across the parallel pulls. Their spans can overlap.
        key = (resource if ' ' in resource else 'Image layers', action)
        spans[key] = (spans.get(key, (at, at))[0], at)

    return [
        f'| {resource} | {action} | {first - start:.2f} | {last - start:.2f} |'
        for (resource, action), (first, last) in spans.items()
    ]


def summarize(state: Path, summary: Path) -> None:
    """Write available phases even when some timing sources are unavailable."""
    started = (state / 'started').read_text().strip()
    returned = (state / 'returned').read_text().strip()
    start, end = float(started), float(returned)
    ready = float((state / 'ready').read_text().strip())
    lines = [
        '### Test service startup',
        '',
        f'Compose returned after **{end - start:.2f}s**. Ready step waited **{max(0.0, end - ready):.2f}s**.',
        '',
        'Seconds since Compose launch. Progress and container messages are sampled from Compose output.',
        '',
        '| Resource | Event | First (s) | Last (s) |',
        '| --- | --- | ---: | ---: |',
    ]
    try:
        lines.extend(_rows(state, start) or ['| Images | No pull progress observed | | |'])
    except OSError, TypeError, ValueError:
        warn()
        lines.append('| Images | Progress unavailable | | |')

    try:
        events = json.loads((state / 'engine.json').read_text())
        lines.extend(
            f'| {service} | {action} | {at - start:.2f} | {at - start:.2f} |' for service, action, at in events
        )
        observed = {(service, action) for service, action, _ in events}
        expected = {(service, action) for service in _CONTAINER_SERVICES for action in _CONTAINER_ACTIONS}
        if not expected <= observed:
            warn()
            lines.append('| Containers | Engine events incomplete | | |')
    except OSError, TypeError, ValueError:
        warn()
        lines.append('| Containers | Engine events unavailable | | |')

    report = '\n'.join(lines) + '\n'
    print(report, end='')
    with summary.open('a', encoding='utf-8') as output:
        output.write(report)


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'capture':
            capture(Path(sys.argv[2]), int(sys.argv[3]))
        else:
            summarize(Path(os.environ['QARNESS_CI_COMPOSE_STATE']), Path(os.environ['GITHUB_STEP_SUMMARY']))
    except KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError:
        warn()
