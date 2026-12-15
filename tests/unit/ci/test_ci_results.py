import json
import os
import subprocess
import sys

from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / '.github/scripts/ci_results.py'
pytestmark = pytest.mark.unit

SOURCE = '1' * 40
DIGEST = '2' * 64
PROOF = {'result': 'success', 'outputs': {'source_sha': SOURCE, 'contract_sha256': DIGEST}}


def _aggregate(workflow: str, needs: dict[str, object], r5: str = 'true') -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), workflow],
        env={
            **os.environ,
            'CI_NEEDS': json.dumps(needs),
            'CI_R5': r5,
            'CI_DAEMON_CHECKS': 'true',
            'GITHUB_SHA': SOURCE,
            'EXPECTED_CONTRACT_SHA256': DIGEST,
        },
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize('result', ['success', 'skipped', 'cancelled', 'failure', 'missing'])
def test_selected_daemon_result_must_succeed(result: str) -> None:
    """Reject a selected reusable workflow unless its result is success."""
    needs: dict[str, object] = {
        'paths': {
            'result': 'success',
            'outputs': dict.fromkeys(('common', 'controller', 'author_mcp'), 'false')
            | {'daemon': 'true', 'r5': 'true'},
        },
        'boundaries': {'result': 'success'},
        'secrets': {'result': 'success'},
        'contract-candidate': PROOF,
        'controller-contract': PROOF,
        **{key: {'result': 'skipped'} for key in ('controller-checks', 'controller-tests', 'controller-image')},
    }
    if result != 'missing':
        needs['daemon'] = PROOF | {'result': result}
    aggregate = _aggregate('ci', needs)

    assert aggregate.returncode == int(result != 'success')
    if result != 'success':
        assert f'daemon: expected success, got {result}' in aggregate.stdout


@pytest.mark.parametrize('value', ['', 'True', 'no'])
def test_invalid_path_output_fails(value: str) -> None:
    """Treat empty or malformed path outputs as CI failures."""
    result = _aggregate('ci', {'paths': {'result': 'success', 'outputs': {'r5': value}}})
    assert result.returncode == 1
    assert 'Invalid or missing path outputs:' in result.stdout
    assert 'r5' in result.stdout


@pytest.mark.parametrize(
    ['r5', 'amd64', 'arm64', 'passed'],
    [
        ('true', 'success', 'success', True),
        ('true', 'success', 'skipped', False),
        ('true', 'failure', 'success', False),
        ('false', 'skipped', 'skipped', True),
        ('false', 'success', 'skipped', False),
    ],
)
def test_daemon_aggregates_each_platform(r5: str, amd64: str, arm64: str, *, passed: bool) -> None:
    """Require the actual result of each platform when selected, or skips for both otherwise."""
    result = _aggregate(
        'daemon',
        {
            'contract': PROOF,
            'checks': {'result': 'success'},
            'socket-rootless': {'result': 'success'},
            'smoke-amd64': {'result': amd64},
            'smoke-arm64': {'result': arm64},
        },
        r5,
    )
    assert result.returncode == int(not passed), result.stdout


@pytest.mark.parametrize('field', ['source_sha', 'contract_sha256'])
def test_different_consumer_proof_fails(field: str) -> None:
    """Reject success when one consumer reports the wrong SHA or digest."""
    good = {'result': 'success'}
    needs: dict[str, object] = dict.fromkeys(
        ('boundaries', 'secrets', 'controller-checks', 'controller-tests', 'controller-image'), good
    )
    needs['paths'] = good | {
        'outputs': dict.fromkeys(('common', 'controller', 'daemon', 'r5', 'author_mcp'), 'true'),
    }
    needs.update({'contract-candidate': PROOF, 'daemon': PROOF})
    needs['controller-contract'] = good | {'outputs': {'source_sha': SOURCE, 'contract_sha256': DIGEST} | {field: ''}}

    result = _aggregate('ci', needs)
    assert result.returncode == 1
    assert 'controller-contract: contract proof differs' in result.stdout
