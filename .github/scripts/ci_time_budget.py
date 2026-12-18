"""Report the elapsed steps of each CI job against its warning budget."""

import json
import os
import subprocess
import time

from pathlib import Path

BUDGETS = {
    'paths': 12,
    'boundaries': 40,
    'secrets': 35,
    'controller-checks': 75,
    'controller-tests': 90,
    'controller-image': 55,
    'author-mcp-wheel': 90,
    'result': 15,
}


def _warn(detail: str) -> None:
    print(f'::warning title=CI timing telemetry unavailable::{detail}')


def _image_cache_detail() -> str:
    metadata = os.environ.get('CI_IMAGE_BUILD_METADATA')
    if not metadata:
        return 'BuildKit cache: unavailable.'
    try:
        build_ref = json.loads(metadata)['buildx.build.ref']
        if not isinstance(build_ref, str):
            raise TypeError('invalid build reference')
        builder, _, ref = build_ref.split('/')
        result = subprocess.run(
            ['docker', 'buildx', 'history', 'logs', '--builder', builder, '--progress=rawjson', '--', ref],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        # Count completed RUN steps rather than cached metadata and base layers.
        steps = {}
        for line in result.stdout.splitlines():
            if not line.startswith('{'):
                continue
            for vertex in json.loads(line).get('vertexes', []):
                if vertex.get('completed') and '] RUN ' in vertex['name']:
                    steps[vertex['digest']] = vertex.get('cached') is True
        if not steps:
            raise ValueError('build history has no completed RUN steps')
        cached = sum(steps.values())
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as _error:
        _warn('Could not read the controller image build cache result.')
        return 'BuildKit cache: unavailable.'
    status = 'hit' if cached else 'miss'
    return f'BuildKit cache: {status} ({cached}/{len(steps)} RUN steps cached).'


def main() -> None:
    """Report time and optional build cache data without changing job status."""
    try:
        job = os.environ['GITHUB_JOB']
        budget = BUDGETS[job]
        started = int(os.environ['CI_JOB_STARTED_NS'])
        now = time.monotonic_ns()
        if not 0 <= started <= now:
            raise ValueError('start time is outside the monotonic clock range')
        elapsed = (now - started) / 1_000_000_000
    except (KeyError, OSError, ValueError) as _error:
        _warn('Could not measure the CI job duration.')
        return

    shard = os.environ.get('CI_CONTROLLER_TEST_SHARD')
    label = f'{job} (shard {shard})' if job == 'controller-tests' and shard and shard.isdecimal() else job
    detail = f'{label} took {elapsed:.1f}s (budget {budget}s).'
    if elapsed > budget:
        print(f'::warning title=CI time budget exceeded::{detail}')
    else:
        print(detail)

    cache_detail = f'\n\n{_image_cache_detail()}' if job == 'controller-image' else ''
    try:
        with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as summary:
            print(f'### CI job time\n\n{detail}{cache_detail}', file=summary)
    except (KeyError, OSError) as _error:
        _warn('Could not write the CI job time summary.')


if __name__ == '__main__':
    main()
