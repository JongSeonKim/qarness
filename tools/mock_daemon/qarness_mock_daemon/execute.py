"""What the mock says happened to a task it was allowed to start. The scene decides; no CLI runs."""

import base64

from dataclasses import dataclass
from typing import Any

from qarness_mock_daemon import constants


@dataclass(frozen=True, slots=True)
class ArtifactFile:
    """One file the mock made for a declared artifact slot."""

    artifact_id: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Outcome:
    """How one execution ended."""

    state: str
    reason: str | None
    observed_model: str | None
    output: dict[str, object]
    files: tuple[ArtifactFile, ...] = ()

    @property
    def model_source(self) -> str:
        return 'unconfirmed' if self.observed_model is None else 'provider_event'


def _step(step_id: str, status: str, observed: str, artifact_ids: list[str]) -> dict[str, object]:
    return {
        'step_id': step_id,
        'status': status,
        'observed': f'{constants.MOCK_PREFIX} {observed}',
        'evidence_kinds': [],
        'artifact_ids': artifact_ids,
    }


def _file_bytes(path: str, artifact_id: str) -> bytes:
    if path.rsplit('.', 1)[-1].lower() == 'png':
        return base64.b64decode(constants.MOCK_PNG_BASE64)
    text = f'{constants.MOCK_PREFIX} {constants.MOCK_FILE_NOTICE}\n{artifact_id}\n'
    return text.encode('utf-8')


def _result(job_spec: dict[str, Any], scene: str) -> tuple[dict[str, object], tuple[ArtifactFile, ...]]:
    ids = [step['step_id'] for step in job_spec['input']['steps']]
    paths = {item['artifact_id']: item['path'] for item in job_spec.get('artifacts', [])}
    slots = {step['step_id']: list(step.get('artifact_ids', [])) for step in job_spec['input']['steps']}
    # The second step, or the only one, is the one that fails or blocks.
    troubled = min(1, len(ids) - 1)
    statuses = ['passed'] * len(ids)
    verdict, summary = 'PASS', '모든 단계가 기대와 같다'
    if scene == 'fail':
        statuses[troubled] = 'failed'
        verdict, summary = 'FAIL', '기대와 다른 단계가 있다'
    elif scene == 'blocked':
        statuses[troubled] = 'blocked'
        statuses[troubled + 1 :] = ['not_run'] * (len(ids) - troubled - 1)
        verdict, summary = 'BLOCKED', '단계가 막혀 끝까지 확인하지 못했다'

    steps: list[dict[str, object]] = []
    files: list[ArtifactFile] = []
    for index, step_id in enumerate(ids):
        status = statuses[index]
        artifact_ids: list[str] = []
        if status == 'not_run':
            observed = '앞 단계가 막혀 실행하지 않았다'
        elif scene == 'fail' and status == 'failed':
            observed = '기대한 결과와 다르다'
        elif scene == 'blocked' and status == 'blocked':
            observed = '다음 화면으로 갈 수 없다'
        else:
            observed = '기대한 결과가 보인다'
        for artifact_id in slots[step_id]:
            if artifact_id not in paths:
                continue
            artifact_ids.append(artifact_id)
            files.append(ArtifactFile(artifact_id=artifact_id, data=_file_bytes(paths[artifact_id], artifact_id)))
        steps.append(_step(step_id, status, observed, artifact_ids))
    return {
        'format': 'qarness.exec-result/1',
        'verdict': verdict,
        'summary': f'{constants.MOCK_PREFIX} {summary}',
        'steps': steps,
    }, tuple(files)


def execute(job_spec: dict[str, Any], scene: str) -> Outcome:
    """End the task as the scene says, with the files each executed step declared."""
    if scene == 'cli-error':
        return Outcome('failed', constants.CLI_ERROR_REASON, None, {})
    observed: str | None = job_spec['requested_model']
    if scene == 'model-unconfirmed':
        observed = None
    elif scene == 'model-mismatch':
        observed = constants.MISMATCHED_MODEL
    output, files = _result(job_spec, scene)
    return Outcome('succeeded', None, observed, output, files)
