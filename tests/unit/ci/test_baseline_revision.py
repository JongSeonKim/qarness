import os
import subprocess
import sys

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]


def test_baseline_revision_check_runs_without_deployment_settings() -> None:
    """Check the revision graph in a CI job that has no deployment environment or `.env` file."""
    # TEST_ENV keeps Settings from reading a developer's backend/.env.
    result = subprocess.run(
        [sys.executable, '-m', 'backend.scripts.check_baseline_revision'],
        cwd=ROOT,
        env={'PATH': os.environ['PATH'], 'TEST_ENV': 'true'},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
