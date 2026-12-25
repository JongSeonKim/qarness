"""Contract tables copied from qarness-bmad and read by server tests."""

from pathlib import Path
from typing import Any

import yaml

_FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'


def _load(name: str) -> dict[str, Any]:
    return yaml.safe_load((_FIXTURES / 'contracts' / f'{name}.yaml').read_text(encoding='utf-8'))


DISPATCH = _load('dispatch')
ACTIONS = _load('run_actions')
CASE_RUNS = _load('case_runs')
EVIDENCE = _load('evidence')
INBOX = _load('inbox_rows')
HOME_INBOX = _load('inbox')
ROUND_SUMMARY = _load('round_summary')
STREAM = _load('change_stream')
WAKE = _load('wake')
WORKLOAD = _load('workload')
DAEMON_CONTROL = yaml.safe_load((_FIXTURES / 'daemon/daemon-control.yaml').read_text(encoding='utf-8'))
