import json
import os
import runpy
import subprocess
import time

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
JOBS = (
    'paths',
    'boundaries',
    'secrets',
    'controller-checks',
    'controller-tests',
    'controller-image',
    'author-mcp-wheel',
    'result',
)
UNAVAILABLE = '::warning title=CI timing telemetry unavailable::'
OVER_BUDGET = '::warning title=CI time budget exceeded::'
pytestmark = pytest.mark.unit


@pytest.fixture(scope='module')
def workflow_jobs() -> dict:
    """Load the actual CI step commands for every job."""
    return yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())['jobs']


def _step(workflow_jobs: dict, job: str, name: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    step = next(step for step in workflow_jobs[job]['steps'] if step.get('name') == name)
    assert 'continue-on-error' not in step
    return subprocess.run(
        ['bash', '-e', '-c', step['run']],
        cwd=ROOT,
        env={**os.environ, 'GITHUB_JOB': job, **env},
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize('job', JOBS)
@pytest.mark.parametrize('seconds', [1, 120], ids=['within-budget', 'over-budget'])
def test_all_jobs_report_budget(workflow_jobs: dict, job: str, seconds: int, tmp_path: Path) -> None:
    """Every job records its elapsed time and warns when it exceeds its budget."""
    (tmp_path / 'sitecustomize.py').write_text('import time\ntime.monotonic_ns = lambda: 200_000_000_000\n')
    summary = tmp_path / 'summary.md'
    outcome = _step(
        workflow_jobs,
        job,
        'Report job time budget',
        {
            'PYTHONPATH': str(tmp_path),
            'CI_JOB_STARTED_NS': str((200 - seconds) * 1_000_000_000),
            'GITHUB_STEP_SUMMARY': str(summary),
        },
    )
    assert outcome.returncode == 0
    assert f'{job} took {seconds}.0s' in summary.read_text()
    assert (OVER_BUDGET in outcome.stdout) == (seconds == 120)
    assert UNAVAILABLE not in outcome.stdout


@pytest.mark.parametrize('job', JOBS)
def test_start_time_write_failure_warns(workflow_jobs: dict, job: str, tmp_path: Path) -> None:
    """A start step that cannot append to GITHUB_ENV still succeeds with a warning."""
    outcome = _step(workflow_jobs, job, 'Record job start time', {'GITHUB_ENV': str(tmp_path)})
    assert outcome.returncode == 0
    assert UNAVAILABLE in outcome.stdout


@pytest.mark.parametrize(
    'start',
    ['', 'invalid', '-1', '999999999999999999999999999'],
    ids=[
        'empty',
        'malformed',
        'negative',
        'future',
    ],
)
def test_invalid_start_time_parser(
    start: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exercise all invalid clock inputs directly through the shared script."""
    summary = tmp_path / 'summary.md'
    monkeypatch.setenv('GITHUB_JOB', 'paths')
    monkeypatch.setenv('CI_JOB_STARTED_NS', start)
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    runpy.run_path(str(ROOT / '.github/scripts/ci_time_budget.py'), run_name='__main__')
    output = capsys.readouterr().out
    assert UNAVAILABLE in output
    assert OVER_BUDGET not in output
    assert not summary.exists()


@pytest.mark.parametrize('job', JOBS)
@pytest.mark.parametrize('start', ['', 'invalid'], ids=['empty', 'malformed'])
def test_invalid_start_time_warns(workflow_jobs: dict, job: str, start: str, tmp_path: Path) -> None:
    """Bad timing data emits a telemetry warning without changing the job conclusion."""
    summary = tmp_path / 'summary.md'
    outcome = _step(
        workflow_jobs,
        job,
        'Report job time budget',
        {'CI_JOB_STARTED_NS': start, 'GITHUB_STEP_SUMMARY': str(summary)},
    )
    assert outcome.returncode == 0
    assert UNAVAILABLE in outcome.stdout
    assert OVER_BUDGET not in outcome.stdout
    assert not summary.exists()


@pytest.mark.parametrize('job', JOBS)
def test_summary_write_failure_warns(workflow_jobs: dict, job: str, tmp_path: Path) -> None:
    """Failure to write the summary preserves the measured duration and step success."""
    outcome = _step(
        workflow_jobs,
        job,
        'Report job time budget',
        {'CI_JOB_STARTED_NS': str(time.monotonic_ns()), 'GITHUB_STEP_SUMMARY': str(tmp_path)},
    )
    assert outcome.returncode == 0
    assert f'{job} took' in outcome.stdout
    assert 'Could not write the CI job time summary.' in outcome.stdout


@pytest.mark.parametrize(('cached', 'expected'), [(True, 'hit (1/1'), (False, 'miss (0/1'), (None, 'unavailable')])
def test_controller_image_cache_summary(
    workflow_jobs: dict, expected: str, tmp_path: Path, *, cached: bool | None
) -> None:
    """Only completed Dockerfile RUN steps count towards the cache result."""
    vertices = [{'digest': 'internal', 'name': '[internal] load cache', 'cached': True, 'completed': 'done'}]
    if cached is not None:
        vertices.extend([
            {'digest': 'run', 'name': '[stage 2/2] RUN false'},
            {'digest': 'run', 'name': '[stage 2/2] RUN false', 'cached': cached, 'completed': 'done'},
        ])
    docker = tmp_path / 'docker'
    history = tmp_path / 'history.json'
    history.write_text(json.dumps({'vertexes': vertices}) + '\n', encoding='utf-8')
    docker.write_text(f'#!/bin/sh\ncat "{history}"\n', encoding='utf-8')
    docker.chmod(0o755)
    summary = tmp_path / 'summary.md'
    outcome = _step(
        workflow_jobs,
        'controller-image',
        'Report job time budget',
        {
            'PATH': f'{tmp_path}{os.pathsep}{os.environ["PATH"]}',
            'CI_JOB_STARTED_NS': str(time.monotonic_ns()),
            'GITHUB_STEP_SUMMARY': str(summary),
            'CI_IMAGE_BUILD_METADATA': json.dumps({'buildx.build.ref': 'builder/node/ref'}),
        },
    )
    assert outcome.returncode == 0
    assert f'BuildKit cache: {expected}' in summary.read_text()


@pytest.mark.parametrize('shard', [0, 1])
def test_controller_tests_summary_labels_shard(workflow_jobs: dict, tmp_path: Path, shard: int) -> None:
    """The shard's actual matrix value appears in its CI summary."""
    steps = workflow_jobs['controller-tests']['steps']
    test_step = next(step for step in steps if step.get('name') == 'Run PostgreSQL tests and check Alembic drift')
    report_step = next(step for step in steps if step.get('name') == 'Report job time budget')
    assert report_step['env']['CI_CONTROLLER_TEST_SHARD'] == test_step['env']['CI_SHARD_INDEX']
    summary = tmp_path / 'summary.md'
    outcome = _step(
        workflow_jobs,
        'controller-tests',
        'Report job time budget',
        {
            'CI_JOB_STARTED_NS': str(time.monotonic_ns()),
            'GITHUB_STEP_SUMMARY': str(summary),
            'CI_CONTROLLER_TEST_SHARD': str(shard),
        },
    )
    assert outcome.returncode == 0
    assert f'controller-tests (shard {shard}) took' in summary.read_text()
