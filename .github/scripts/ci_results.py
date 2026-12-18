"""Fail CI when a required job is absent, skipped, cancelled, or failed."""

import json
import os

from pathlib import Path

from ci_shard_reports import verify_reports

SCOPED_JOBS = {
    'controller-checks': 'controller_checks',
    'controller-tests': 'controller',
    'controller-image': 'controller_image',
    'author-mcp-wheel': 'author_mcp',
}
PATH_OUTPUTS = ('common', *SCOPED_JOBS.values())


def main() -> int:
    needs = json.loads(os.environ['CI_NEEDS'])
    outputs = needs.get('paths', {}).get('outputs', {})
    invalid = [name for name in PATH_OUTPUTS if outputs.get(name) not in ('true', 'false')]
    if invalid:
        print(f'Invalid or missing path outputs: {", ".join(invalid)}')
    full = os.environ.get('GITHUB_EVENT_NAME') != 'pull_request' or outputs.get('common') == 'true'
    expected = dict.fromkeys(('paths', 'boundaries', 'secrets'), 'success')
    expected.update({
        job: 'success' if full or outputs.get(scope) == 'true' else 'skipped' for job, scope in SCOPED_JOBS.items()
    })

    failed = bool(invalid)
    if full and any(outputs.get(scope) != 'true' for scope in PATH_OUTPUTS):
        print('Full CI requires all path outputs to be true')
        failed = True
    for name, wanted in expected.items():
        actual = needs.get(name, {}).get('result', 'missing')
        if actual != wanted:
            print(f'{name}: expected {wanted}, got {actual}')
            failed = True
    if not failed and outputs.get('controller') == 'true':
        try:
            verify_reports(Path(os.environ.get('CI_SHARD_REPORTS', '.ci-controller-shards')))
        except (OSError, KeyError, TypeError, ValueError) as error:
            print(f'Controller shard verification failed: {error}')
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
