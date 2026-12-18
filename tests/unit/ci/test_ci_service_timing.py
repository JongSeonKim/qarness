import json
import os
import subprocess
import sys
import time

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.support import ci_setup_timing
from tests.support.ci_setup_timing import setup_phase

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / '.github/scripts/ci_service_timing.py'
pytestmark = pytest.mark.unit


def _await_file(path: Path, text: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists() and text in path.read_text():
            return
        time.sleep(0.02)
    pytest.fail(f'{path.name} did not contain {text!r}')


def test_service_timing_records_live_progress_and_engine_events(tmp_path: Path) -> None:
    """Record progress before Compose exits and report both pull and engine milestones."""
    start = int(time.time()) - 1
    (tmp_path / 'started').write_text(str(start))
    (tmp_path / 'log').write_text(' Image postgres:17 Pulling\n')
    docker = tmp_path / 'docker'
    events = [
        json.dumps({
            'Action': action,
            'Actor': {'Attributes': {'com.docker.compose.service': service}},
            'timeNano': (start + after) * 10**9,
        })
        for service in ('postgres', 'seaweedfs')
        for action, after in (('create', 2), ('start', 3), ('health_status: healthy', 4))
    ]
    docker.write_text("#!/bin/sh\ncat <<'EVENTS'\n" + '\n'.join(events) + '\nEVENTS\n')
    docker.chmod(0o755)

    observer_env = {**os.environ, 'PATH': f'{tmp_path}{os.pathsep}{os.environ["PATH"]}'}
    with subprocess.Popen(
        [sys.executable, str(SCRIPT), 'capture', str(tmp_path), str(os.getpid())], env=observer_env
    ) as observer:
        try:
            _await_file(tmp_path / 'progress.jsonl', 'Pulling')
            with (tmp_path / 'log').open('a') as log:
                log.write(' 0123456789ab Downloading 20MB\n 0123456789ab Extracting 20MB\n')
            _await_file(tmp_path / 'progress.jsonl', 'Extracting')
            (tmp_path / 'returned').write_text(str(start + 5))
            (tmp_path / 'ready').write_text(str(start + 2))
            (tmp_path / 'status').write_text('0\n')
            assert observer.wait(timeout=5) == 0
        finally:
            if observer.poll() is None:
                observer.terminate()

    assert (tmp_path / 'engine.json').is_file()
    docker.unlink()  # The summary should use the saved events, even after Docker is gone.
    summary = tmp_path / 'summary'
    out = subprocess.run(
        [sys.executable, str(SCRIPT), 'summary'],
        env={
            **os.environ,
            'QARNESS_CI_COMPOSE_STATE': str(tmp_path),
            'GITHUB_STEP_SUMMARY': str(summary),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0
    assert 'CI timing telemetry unavailable' not in out.stdout
    report = summary.read_text()
    assert report in out.stdout
    assert 'Compose returned after **5.00s**. Ready step waited **3.00s**' in report
    assert '| Image postgres:17 | Pulling |' in report
    assert '| Image layers | Extracting |' in report
    assert '| postgres | start | 3.00 |' in report
    assert '| seaweedfs | health_status: healthy | 4.00 |' in report


@pytest.mark.parametrize('compose_status', [0, 17])
def test_observer_failure_preserves_compose_conclusion(tmp_path: Path, compose_status: int) -> None:
    """A failed observer can neither break a healthy stack nor hide a Compose failure."""
    for name, command in (
        ('docker', f'exit {compose_status}'),
        ('flock', 'exit 0'),
        ('python3', 'exit 70'),
    ):
        shim = tmp_path / name
        shim.write_text(f'#!/bin/sh\n{command}\n')
        shim.chmod(0o755)
    env_file = tmp_path / 'env'
    env = {
        **os.environ,
        'PATH': f'{tmp_path}{os.pathsep}{os.environ["PATH"]}',
        'RUNNER_TEMP': str(tmp_path),
        'GITHUB_ENV': str(env_file),
    }
    launcher = ROOT / '.github/scripts/test_stack.sh'
    subprocess.run(['bash', str(launcher), 'start'], cwd=ROOT, env=env, check=True)
    _, state = env_file.read_text().strip().split('=', 1)
    _await_file(Path(state) / 'status', str(compose_status))
    result = subprocess.run(
        ['bash', str(launcher), 'ready'], cwd=ROOT, env={**env, 'QARNESS_CI_COMPOSE_STATE': state}, check=False
    )
    assert result.returncode == compose_status


def test_duplicate_engine_event_does_not_hide_missing_service_event(tmp_path: Path) -> None:
    """Every service needs its own creation, startup, and healthy event."""
    (tmp_path / 'started').write_text('10')
    (tmp_path / 'returned').write_text('15')
    (tmp_path / 'ready').write_text('12')
    (tmp_path / 'progress.jsonl').touch()
    events = [
        ('postgres', 'create', 11),
        ('postgres', 'start', 12),
        ('postgres', 'health_status: healthy', 13),
        ('postgres', 'health_status: healthy', 14),
        ('seaweedfs', 'start', 12),
        ('seaweedfs', 'health_status: healthy', 14),
    ]
    (tmp_path / 'engine.json').write_text(json.dumps(events))
    summary = tmp_path / 'summary'
    result = subprocess.run(
        [sys.executable, str(SCRIPT), 'summary'],
        env={**os.environ, 'QARNESS_CI_COMPOSE_STATE': str(tmp_path), 'GITHUB_STEP_SUMMARY': str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert 'CI timing telemetry unavailable' in result.stdout
    assert 'Engine events incomplete' in summary.read_text()


def test_pytest_setup_summary_preserves_operation_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The attempted phase remains failed with either a working or unavailable summary."""
    summary = tmp_path / 'summary'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    with pytest.raises(RuntimeError, match='migration failed'), setup_phase('Alembic'):
        raise RuntimeError('migration failed')
    report = summary.read_text()
    assert 'Alembic started at' in report
    assert 'Alembic failed at' in report

    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(tmp_path))
    with pytest.raises(RuntimeError, match='migration failed'), setup_phase('Alembic'):
        raise RuntimeError('migration failed')
    with setup_phase('PostgreSQL'):
        pass


@pytest.mark.parametrize('clock_calls', [[OSError('clock unavailable')], [1.0, OSError('clock unavailable')]])
@pytest.mark.parametrize('migration_fails', [False, True])
def test_setup_clock_failure_preserves_operation_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    clock_calls: list[float | OSError],
    *,
    migration_fails: bool,
) -> None:
    """A clock error on entry or exit preserves both success and the original exception."""
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(tmp_path / 'summary'))
    monkeypatch.setattr(ci_setup_timing, 'time', SimpleNamespace(monotonic=Mock(side_effect=clock_calls)))
    migration_error = RuntimeError('migration failed')
    migration = Mock(side_effect=migration_error if migration_fails else None)
    if migration_fails:
        with pytest.raises(RuntimeError) as failure, setup_phase('Alembic'):
            migration()
        assert failure.value is migration_error
    else:
        with setup_phase('Alembic'):
            migration()
    migration.assert_called_once_with()
    assert 'CI timing telemetry unavailable' in capsys.readouterr().out
