import json
import os
import subprocess
import sys

from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / '.github/scripts/ci_results.py'
pytestmark = pytest.mark.unit


def _aggregate(needs: dict[str, object]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        env={**os.environ, 'CI_NEEDS': json.dumps(needs)},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize('result', ['success', 'skipped', 'cancelled', 'failure', 'missing'])
def test_selected_controller_result_must_succeed(result: str) -> None:
    """Reject a selected controller job unless it succeeds."""
    needs: dict[str, object] = {
        'paths': {
            'result': 'success',
            'outputs': {'common': 'false', 'controller': 'true', 'author_mcp': 'false'},
        },
        **{key: {'result': 'success'} for key in ('boundaries', 'secrets', 'controller-checks', 'controller-image')},
        'author-mcp-wheel': {'result': 'skipped'},
    }
    if result != 'missing':
        needs['controller-tests'] = {'result': result}
    aggregate = _aggregate(needs)

    assert aggregate.returncode == int(result != 'success')
    if result != 'success':
        assert f'controller-tests: expected success, got {result}' in aggregate.stdout


@pytest.mark.parametrize('result', ['success', 'skipped', 'cancelled', 'failure', 'missing'])
def test_selected_wheel_result_must_succeed(result: str) -> None:
    """Require successful wheel tests for an author-only change that skips controller jobs."""
    needs: dict[str, object] = {
        'paths': {
            'result': 'success',
            'outputs': {'common': 'false', 'controller': 'false', 'author_mcp': 'true'},
        },
        **{key: {'result': 'success'} for key in ('boundaries', 'secrets')},
        **{key: {'result': 'skipped'} for key in ('controller-checks', 'controller-tests', 'controller-image')},
    }
    if result != 'missing':
        needs['author-mcp-wheel'] = {'result': result}
    aggregate = _aggregate(needs)
    assert aggregate.returncode == int(result != 'success')
    if result != 'success':
        assert f'author-mcp-wheel: expected success, got {result}' in aggregate.stdout


@pytest.mark.parametrize('value', ['', 'True', 'no'])
def test_invalid_path_output_fails(value: str) -> None:
    """Treat empty or malformed path outputs as CI failures."""
    result = _aggregate({'paths': {'result': 'success', 'outputs': {'controller': value}}})
    assert result.returncode == 1
    assert 'Invalid or missing path outputs:' in result.stdout
    assert 'controller' in result.stdout
