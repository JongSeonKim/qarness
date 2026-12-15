"""Fail CI when a required job is absent, skipped, cancelled, or failed."""

import json
import os
import sys

CONTROLLER = ('controller-checks', 'controller-tests', 'controller-image')
DAEMON = ('checks', 'socket-rootless')
SMOKE_PLATFORMS = {'smoke-amd64': 'linux/amd64', 'smoke-arm64': 'linux/arm64'}
PATH_OUTPUTS = ('common', 'controller', 'daemon', 'r5', 'author_mcp')


def main(workflow: str) -> int:
    needs = json.loads(os.environ['CI_NEEDS'])
    if workflow == 'ci':
        outputs = needs.get('paths', {}).get('outputs', {})
        invalid = [name for name in PATH_OUTPUTS if outputs.get(name) not in ('true', 'false')]
        if invalid:
            print(f'Invalid or missing path outputs: {", ".join(invalid)}')
        if outputs.get('r5') == 'true' and outputs.get('daemon') != 'true':
            invalid.append('r5')
            print('R5 requires daemon CI')
        if outputs.get('common') == 'true' and not all(
            outputs.get(scope) == 'true' for scope in ('controller', 'daemon')
        ):
            invalid.append('common')
            print('Common changes require both controller and daemon CI')
        expected = dict.fromkeys(('paths', 'boundaries', 'secrets'), 'success')
        for scope, jobs in [('controller', CONTROLLER), ('daemon', ('daemon',))]:
            expected.update(dict.fromkeys(jobs, 'success' if outputs.get(scope) == 'true' else 'skipped'))
    else:
        r5 = os.environ.get('CI_R5')
        invalid = [] if r5 in ('true', 'false') else ['r5']
        expected = dict.fromkeys(DAEMON, 'success')
        expected.update(dict.fromkeys(SMOKE_PLATFORMS, 'success' if r5 == 'true' else 'skipped'))

    failed = bool(invalid)
    for name, wanted in expected.items():
        actual = needs.get(name, {}).get('result', 'missing')
        if actual != wanted:
            print(f'{name}: expected {wanted}, got {actual}')
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))
