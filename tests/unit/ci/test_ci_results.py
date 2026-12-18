import json
import os
import subprocess
import sys

from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / '.github/scripts/ci_results.py'
pytestmark = pytest.mark.unit


def _aggregate(needs: dict[str, object], directory: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        env={**os.environ, 'CI_NEEDS': json.dumps(needs)},
        cwd=directory,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize('result', ['success', 'skipped', 'cancelled', 'failure', 'missing'])
def test_selected_controller_result_must_succeed(result: str, tmp_path: Path) -> None:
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
    if result == 'success':
        _reports(tmp_path, ('first', 'second'))
    aggregate = _aggregate(needs, tmp_path)

    assert aggregate.returncode == int(result != 'success')
    if result != 'success':
        assert f'controller-tests: expected success, got {result}' in aggregate.stdout


@pytest.mark.parametrize('result', ['success', 'skipped', 'cancelled', 'failure', 'missing'])
def test_selected_wheel_result_must_succeed(result: str, tmp_path: Path) -> None:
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
    aggregate = _aggregate(needs, tmp_path)
    assert aggregate.returncode == int(result != 'success')
    if result != 'success':
        assert f'author-mcp-wheel: expected success, got {result}' in aggregate.stdout


@pytest.mark.parametrize('value', ['', 'True', 'no'])
def test_invalid_path_output_fails(value: str, tmp_path: Path) -> None:
    """Treat empty or malformed path outputs as CI failures."""
    result = _aggregate({'paths': {'result': 'success', 'outputs': {'controller': value}}}, tmp_path)
    assert result.returncode == 1
    assert 'Invalid or missing path outputs:' in result.stdout
    assert 'controller' in result.stdout


def _reports(directory: Path, completed: tuple[str, ...]) -> None:
    reports = directory / '.ci-controller-shards'
    reports.mkdir()
    for index, nodeid in enumerate(completed):
        report = {'collected': ['first', 'second'], 'completed': {nodeid: 0.1}}
        (reports / f'shard-{index}.json').write_text(json.dumps(report))


@pytest.mark.parametrize('completed', [('first',), ('first', 'first'), ('first', 'different')])
def test_successful_matrix_requires_complete_disjoint_shard_reports(tmp_path: Path, completed: tuple[str, ...]) -> None:
    """Reject missing, duplicate and out-of-collection tests even if the matrix reports success."""
    needs: dict[str, object] = {
        'paths': {'result': 'success', 'outputs': dict.fromkeys(('common', 'controller', 'author_mcp'), 'true')},
        **{
            key: {'result': 'success'}
            for key in (
                'boundaries',
                'secrets',
                'controller-checks',
                'controller-tests',
                'controller-image',
                'author-mcp-wheel',
            )
        },
    }
    _reports(tmp_path, completed)
    aggregate = _aggregate(needs, tmp_path)
    assert aggregate.returncode == 1
    assert 'Controller shard verification failed:' in aggregate.stdout
