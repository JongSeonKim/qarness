"""Fail CI when a required job is absent, skipped, cancelled, or failed."""

import json
import os

CONTROLLER = ('controller-checks', 'controller-tests', 'controller-image')
PATH_OUTPUTS = ('common', 'controller', 'author_mcp')


def main() -> int:
    needs = json.loads(os.environ['CI_NEEDS'])
    outputs = needs.get('paths', {}).get('outputs', {})
    invalid = [name for name in PATH_OUTPUTS if outputs.get(name) not in ('true', 'false')]
    if invalid:
        print(f'Invalid or missing path outputs: {", ".join(invalid)}')
    common_requires_controller = outputs.get('common') == 'true' and outputs.get('controller') != 'true'
    if common_requires_controller:
        print('Common changes require controller CI')
    expected = dict.fromkeys(('paths', 'boundaries', 'secrets'), 'success')
    expected.update(dict.fromkeys(CONTROLLER, 'success' if outputs.get('controller') == 'true' else 'skipped'))
    expected['author-mcp-wheel'] = 'success' if outputs.get('author_mcp') == 'true' else 'skipped'

    failed = bool(invalid) or common_requires_controller
    for name, wanted in expected.items():
        actual = needs.get(name, {}).get('result', 'missing')
        if actual != wanted:
            print(f'{name}: expected {wanted}, got {actual}')
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
