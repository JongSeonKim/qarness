"""The task sent to the PC, checked against the PC control contract and its examples."""

import json

from pathlib import Path
from typing import Any

import pytest
import yaml

from jsonschema import Draft202012Validator

from backend.app.execution.domain import job_spec

_FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures'
_TABLES = yaml.safe_load((_FIXTURES / 'contracts/run_requests.yaml').read_text(encoding='utf-8'))
_CONTROL = yaml.safe_load((_FIXTURES / 'daemon/daemon-control.yaml').read_text(encoding='utf-8'))


def test_the_fingerprint_matches_the_one_the_pc_reports_for_the_example() -> None:
    """Both sides hash the same canonical form, or no run could ever start."""
    example = (_FIXTURES / 'daemon/task-success.json').read_text(encoding='utf-8')
    steps = {step['id']: step for step in json.loads(example.replace('${account_ref}', 'U1'))['steps']}
    spec = steps['claim']['response']['body']['assignments'][0]['job_spec']

    assert job_spec.fingerprint(spec) == steps['start']['request']['body']['spec_fingerprint']


@pytest.mark.parametrize(('frozen', 'sent'), _TABLES['exec_steps'])
def test_a_step_reaches_the_pc_as_it_was_written(frozen: dict, sent: dict) -> None:
    """Send the number, title and body of a frozen step unchanged."""
    case = job_spec.Case(
        'QA-1', 'Login', '', (job_spec.Step(frozen['stepNo'], frozen['title'], frozen['bodyMarkdown']),), ()
    )
    agent = job_spec.Agent('claude_code', 'mock-exec', 'medium', 'profile', 1)

    spec: Any = job_spec.exec_spec(
        requester_ref='requester',
        case=case,
        sut_targets={'web': 'https://sut.example'},
        sut_version='1',
        agent=agent,
        criteria=job_spec.Criteria(1, '# 증거 기준\n'),
    )

    for name, value in [('JobSpec', spec), ('ExecInput', spec['input'])]:
        Draft202012Validator({'$defs': _CONTROL['$defs'], '$ref': f'#/$defs/{name}'}).validate(value)
    slots = [f's{frozen["stepNo"]}-{name}' for name in ('1', '2', 't')]
    assert spec['input']['steps'] == [sent | {'artifact_ids': slots}]
    assert [artifact['artifact_id'] for artifact in spec['artifacts']] == slots
    # An empty overview and an unused Tool list are left out.
    assert not {'overview', 'tools'} & set(spec['input'])


def test_the_instructions_end_with_the_criteria_and_name_its_kinds() -> None:
    """The PC is told which evidence kinds this revision of the criteria accepts."""
    text = job_spec.instructions(job_spec.Criteria(1, '# 증거 기준\n\n본문\n'))

    assert '`state`·`response`·`presence`만 쓰고' in text
    assert text.endswith('\n\n# 증거 기준\n\n본문\n')
