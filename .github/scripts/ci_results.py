"""Fail CI when a required job is absent, skipped, cancelled, or failed."""

import json
import os
import re
import sys

CONTROLLER = ('controller-checks', 'controller-tests', 'controller-image')
DAEMON = ('checks', 'socket-rootless')
SMOKE_PLATFORMS = {'smoke-amd64': 'linux/amd64', 'smoke-arm64': 'linux/arm64'}
PATH_OUTPUTS = ('common', 'controller', 'daemon', 'r5', 'author_mcp')


def verify_contract_outputs(needs: dict, expected_digest: str, jobs: tuple[str, ...]) -> bool:
    source_sha = os.environ.get('GITHUB_SHA', '')
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha) or source_sha == '0' * 40:
        print('Missing or invalid CI source SHA')
        return False
    if not re.fullmatch(r'[0-9a-f]{64}', expected_digest) or expected_digest == '0' * 64:
        print('Missing or invalid candidate contract_sha256')
        return False
    valid = True
    for job in jobs:
        outputs = needs.get(job, {}).get('outputs', {})
        if outputs.get('source_sha') != source_sha or outputs.get('contract_sha256') != expected_digest:
            print(f'{job}: contract proof differs from the same-run source SHA or contract_sha256')
            valid = False
    if valid:
        print(f'Contract proof: {source_sha} {expected_digest} ({", ".join(jobs)})')
    return valid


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
        proof = ('contract-candidate', 'controller-contract', 'daemon')
        contract_sha = needs.get('contract-candidate', {}).get('outputs', {}).get('contract_sha256', '')
        expected = dict.fromkeys(('paths', 'boundaries', 'secrets', *proof), 'success')
        expected.update(dict.fromkeys(CONTROLLER, 'success' if outputs.get('controller') == 'true' else 'skipped'))
    else:
        r5 = os.environ.get('CI_R5')
        checks = os.environ.get('CI_DAEMON_CHECKS')
        invalid = [name for name, value in [('r5', r5), ('checks', checks)] if value not in ('true', 'false')]
        if r5 == 'true' and checks != 'true':
            invalid.append('r5')
        proof = ('contract',)
        contract_sha = os.environ.get('EXPECTED_CONTRACT_SHA256', '')
        expected = {'contract': 'success'}
        expected.update(dict.fromkeys(DAEMON, 'success' if checks == 'true' else 'skipped'))
        expected.update(dict.fromkeys(SMOKE_PLATFORMS, 'success' if r5 == 'true' else 'skipped'))

    failed = bool(invalid)
    for name, wanted in expected.items():
        actual = needs.get(name, {}).get('result', 'missing')
        if actual != wanted:
            print(f'{name}: expected {wanted}, got {actual}')
            failed = True
    return int(failed or not verify_contract_outputs(needs, contract_sha, proof))


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1]))
