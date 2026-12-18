import base64
import json
import os
import subprocess
import sys
import zlib

from pathlib import Path

import pytest
import yaml

from tests.support.controller_shard import _timings

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.unit


def _run_shard(directory: Path, index: int, failure: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, '-m', 'pytest', '-n1', '-p', 'tests.support.controller_shard', 'test_sample.py'],
        cwd=directory,
        env={
            **os.environ,
            'PYTHONPATH': str(ROOT),
            'CI_SHARD_COUNT': '2',
            'CI_SHARD_INDEX': str(index),
            'CI_SHARD_TIMINGS': '',
            'CI_SHARD_REPORT': str(directory / '.ci-controller-shards' / f'shard-{index}.json'),
            'TEST_WORKER_FAILURE': failure,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def _write_sample(tmp_path: Path) -> None:
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    (tmp_path / 'test_sample.py').write_text('def test_first(): pass\n\ndef test_second(): pass\n')
    (tmp_path / 'conftest.py').write_text(
        """
import os
import signal

from pathlib import Path

import pytest


@pytest.hookimpl(wrapper=True)
def pytest_runtestloop(session):
    result = yield
    worker = getattr(session.config, 'workerinput', {}).get('workerid')
    if worker == 'gw0' and os.environ['TEST_WORKER_FAILURE'] == 'pytest-exit':
        pytest.exit('injected exit after tests', returncode=1)
    return result


@pytest.hookimpl(wrapper=True)
def pytest_sessionfinish(session):
    result = yield
    worker = getattr(session.config, 'workerinput', {}).get('workerid')
    if worker == 'gw0' and os.environ['TEST_WORKER_FAILURE'] == 'late-session-exit':
        pytest.exit('injected late exit', returncode=1)
    return result


@pytest.hookimpl(wrapper=True)
def pytest_cmdline_main(config):
    result = yield
    worker = getattr(config, 'workerinput', {}).get('workerid')
    if worker == 'gw0' and os.environ['TEST_WORKER_FAILURE'] == 'missing-final-status':
        raise RuntimeError('injected failure before pytest returns')
    if worker == 'gw0' and os.environ['TEST_WORKER_FAILURE'] == 'kill-after-final-status':
        exit_file = Path(config.workerinput['controller_shard_exit_file'])
        replace = Path.replace

        def replace_then_kill(path, target):
            committed = replace(path, target)
            if committed == exit_file:
                Path('committed-worker-status').write_bytes(committed.read_bytes())
                os.kill(os.getpid(), signal.SIGKILL)
            return committed

        Path.replace = replace_then_kill
    return result


@pytest.hookimpl(tryfirst=True, specname='pytest_sessionfinish')
def pytest_inject_exitstatus(session):
    worker = getattr(session.config, 'workerinput', {}).get('workerid')
    if worker == 'gw0':
        match os.environ['TEST_WORKER_FAILURE']:
            case 'session-exitstatus':
                session.exitstatus = pytest.ExitCode.TESTS_FAILED
            case 'workeroutput-exitstatus':
                session.config.workeroutput['exitstatus'] = int(pytest.ExitCode.TESTS_FAILED)
"""
    )


@pytest.fixture(scope='module')
def healthy_report(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """Run the unaffected shard once per worker and share only its immutable output."""
    directory = tmp_path_factory.mktemp('healthy-shard')
    _write_sample(directory)
    healthy = _run_shard(directory, 1, '')
    assert healthy.returncode == 0, healthy
    return (directory / '.ci-controller-shards' / 'shard-1.json').read_bytes()


@pytest.mark.parametrize(
    'failure',
    [
        'pytest-exit',
        'session-exitstatus',
        'workeroutput-exitstatus',
        'late-session-exit',
        'missing-final-status',
        'kill-after-final-status',
    ],
)
def test_failed_worker_after_passing_tests_prevents_report_and_timing_cache(
    tmp_path: Path, failure: str, healthy_report: bytes
) -> None:
    """A worker's nonzero exit fails the shard even after reporting every passing test."""
    _write_sample(tmp_path)
    failed = _run_shard(tmp_path, 0, failure)

    if failure == 'kill-after-final-status':
        assert (tmp_path / 'committed-worker-status').read_bytes() == b'0'
    assert '1 passed' in failed.stdout, failed
    assert failed.returncode == 1, failed
    assert 'failed worker' in failed.stdout
    reports = tmp_path / '.ci-controller-shards'
    assert not (reports / 'shard-0.json').exists()
    reports.mkdir(exist_ok=True)
    (reports / 'shard-1.json').write_bytes(healthy_report)

    outputs = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']['paths']['outputs']
    selected = {name: 'true' for name, expr in outputs.items() if expr.startswith('${{ steps.paths.outputs.')}
    needs = {
        'paths': {'result': 'success', 'outputs': selected},
        **{
            name: {'result': 'success'}
            for name in (
                'boundaries',
                'secrets',
                'controller-checks',
                'controller-tests',
                'controller-image',
                'author-mcp-wheel',
            )
        },
    }
    for status, message in (
        ('failure', 'controller-tests: expected success, got failure'),
        ('success', 'Expected successful reports from both controller shards'),
    ):
        needs['controller-tests']['result'] = status
        result = subprocess.run(
            [sys.executable, str(ROOT / '.github/scripts/ci_results.py')],
            cwd=tmp_path,
            env={
                **os.environ,
                'GITHUB_EVENT_NAME': 'push',
                'CI_NEEDS': json.dumps(needs),
                'CI_SHARD_REPORTS': str(reports),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 1
        assert message in result.stdout
        assert not (tmp_path / '.ci-controller-timings.json').exists()


def test_timing_snapshot_ignores_huge_integer_and_keeps_valid_timings() -> None:
    """Unrepresentable timings do not prevent sharding or discard healthy entries."""
    snapshot = base64.b64encode(zlib.compress(json.dumps({'bad': 10**399, 'good': 0.5}).encode())).decode()
    assert _timings(snapshot) == {'good': 0.5}


def test_rerun_downloads_latest_reports_by_shard_across_attempts() -> None:
    """Retrying one job replaces only its shard's report in the same workflow run."""
    workflow = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']
    upload = next(step for step in workflow['controller-tests']['steps'] if 'upload-artifact' in step.get('uses', ''))
    download = next(step for step in workflow['result']['steps'] if 'download-artifact' in step.get('uses', ''))
    assert upload['with']['name'] == 'controller-shard-${{ matrix.shard }}'
    assert upload['with']['overwrite'] is True
    assert 'if' not in upload
    assert download['with']['pattern'] == 'controller-shard-*'
    assert 'run-id' not in download['with']
