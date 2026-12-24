"""What the mock says happened to a task it was allowed to start. The scene decides; no CLI runs."""

from dataclasses import dataclass
from typing import Any

from qarness_mock_daemon import constants


@dataclass(frozen=True, slots=True)
class Outcome:
    """How one execution ended."""

    state: str
    reason: str | None
    observed_model: str | None
    output: dict[str, object]

    @property
    def model_source(self) -> str:
        return 'unconfirmed' if self.observed_model is None else 'provider_event'


def _step(step_id: str, status: str, observed: str) -> dict[str, object]:
    # No file is sent yet, so a step names no evidence.
    return {
        'step_id': step_id,
        'status': status,
        'observed': f'{constants.MOCK_PREFIX} {observed}',
        'evidence_kinds': [],
        'artifact_ids': [],
    }


def _result(job_spec: dict[str, Any], scene: str) -> dict[str, object]:
    ids = [step['step_id'] for step in job_spec['input']['steps']]
    # The second step, or the only one, is the one that fails or blocks.
    troubled = min(1, len(ids) - 1)
    steps = [_step(step_id, 'passed', '기대한 결과가 보인다') for step_id in ids]
    verdict, summary = 'PASS', '모든 단계가 기대와 같다'
    if scene == 'fail':
        steps[troubled] = _step(ids[troubled], 'failed', '기대한 결과와 다르다')
        verdict, summary = 'FAIL', '기대와 다른 단계가 있다'
    elif scene == 'blocked':
        steps[troubled] = _step(ids[troubled], 'blocked', '다음 화면으로 갈 수 없다')
        steps[troubled + 1 :] = [
            _step(step_id, 'not_run', '앞 단계가 막혀 실행하지 않았다') for step_id in ids[troubled + 1 :]
        ]
        verdict, summary = 'BLOCKED', '단계가 막혀 끝까지 확인하지 못했다'
    return {
        'format': 'qarness.exec-result/1',
        'verdict': verdict,
        'summary': f'{constants.MOCK_PREFIX} {summary}',
        'steps': steps,
    }


def execute(job_spec: dict[str, Any], scene: str) -> Outcome:
    """End the task as the scene says."""
    if scene == 'cli-error':
        return Outcome('failed', constants.CLI_ERROR_REASON, None, {})
    observed: str | None = job_spec['requested_model']
    if scene == 'model-unconfirmed':
        observed = None
    elif scene == 'model-mismatch':
        observed = constants.MISMATCHED_MODEL
    return Outcome('succeeded', None, observed, _result(job_spec, scene))
