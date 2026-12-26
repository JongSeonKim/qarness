import hashlib
import struct
import zlib

from dataclasses import dataclass
from typing import Any

from qarness_mock_daemon import constants

_PNG_WIDTH = 1280
_PNG_HEIGHT = 800
_PNG_BAR_HEIGHT = 96
_PNG_GRID_STEP = 160
_PNG_LINE_WIDTH = 2
_PNG_BACKGROUND = (246, 248, 250)
_TEXT_RECORD_LINES = 60
_MOCK_SECRET_PIECES = ('pass', 'word=', 'qwer', '1234')


_OBSERVED = {
    'passed': '기대한 결과가 보인다',
    'failed': '기대한 결과와 다르다',
    'blocked': '다음 화면으로 갈 수 없다',
    'not_run': '앞 단계가 막혀 실행하지 않았다',
}


@dataclass(frozen=True, slots=True)
class ArtifactFile:
    artifact_id: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Outcome:
    state: str
    reason: str | None
    observed_model: str | None
    output: dict[str, object]
    files: tuple[ArtifactFile, ...] = ()
    evidence_access: tuple[dict[str, object], ...] | None = None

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


def _is_png(path: str) -> bool:
    return path.rsplit('.', 1)[-1].lower() == 'png'


def _accent_color(artifact_id: str) -> tuple[int, int, int]:
    digest = hashlib.sha256(artifact_id.encode('utf-8')).digest()
    hue = int.from_bytes(digest[:2], 'big') / 65536
    saturation = 0.55 + digest[2] / 255 * 0.25
    value = 0.55 + digest[3] / 255 * 0.25
    sector = int(hue * 6)
    fraction = hue * 6 - sector
    lower = value * (1 - saturation)
    falling = value * (1 - saturation * fraction)
    rising = value * (1 - saturation * (1 - fraction))
    red, green, blue = (
        (value, rising, lower),
        (falling, value, lower),
        (lower, value, rising),
        (lower, falling, value),
        (rising, lower, value),
        (value, lower, falling),
    )[sector]
    return round(red * 255), round(green * 255), round(blue * 255)


def _blend(color: tuple[int, int, int], background: tuple[int, int, int], weight: float) -> tuple[int, int, int]:
    return (
        round(color[0] * weight + background[0] * (1 - weight)),
        round(color[1] * weight + background[1] * (1 - weight)),
        round(color[2] * weight + background[2] * (1 - weight)),
    )


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def _png_bytes(artifact_id: str) -> bytes:
    accent = _accent_color(artifact_id)
    soft = _blend(accent, _PNG_BACKGROUND, 0.35)
    bar_row = bytes(accent) * _PNG_WIDTH
    soft_bytes = bytes(soft)
    plain = bytearray(bytes(_PNG_BACKGROUND) * _PNG_WIDTH)
    for x in range(0, _PNG_WIDTH, _PNG_GRID_STEP):
        plain[x * 3 : (x + _PNG_LINE_WIDTH) * 3] = soft_bytes * _PNG_LINE_WIDTH
    plain_row = bytes(plain)
    horizontal_row = soft_bytes * _PNG_WIDTH
    zero_row = bytes(_PNG_WIDTH * 3)
    raw = bytearray()
    previous: bytes | None = None
    for y in range(_PNG_HEIGHT):
        if y < _PNG_BAR_HEIGHT:
            row = bar_row
        elif y == _PNG_BAR_HEIGHT or y % _PNG_GRID_STEP == 0:
            row = horizontal_row
        else:
            row = plain_row
        if row == previous:
            raw.append(2)
            raw.extend(zero_row)
        else:
            raw.append(0)
            raw.extend(row)
            previous = row
    header = struct.pack('>IIBBBBB', _PNG_WIDTH, _PNG_HEIGHT, 8, 2, 0, 0, 0)
    return (
        bytes.fromhex('89504e470d0a1a0a')
        + _png_chunk(b'IHDR', header)
        + _png_chunk(b'IDAT', zlib.compress(raw, 6))
        + _png_chunk(b'IEND', b'')
    )


def _text_bytes(artifact_id: str, *, secret: bool) -> bytes:
    lines = [
        f'{constants.MOCK_PREFIX} {constants.MOCK_FILE_NOTICE}',
        artifact_id,
        *(
            f'{constants.MOCK_PREFIX} 기록 {number:02d} · 단계별 확인 내용을 차례로 남긴다'
            for number in range(1, _TEXT_RECORD_LINES + 1)
        ),
    ]
    if secret:
        lines.append(f'{constants.MOCK_PREFIX} {"".join(_MOCK_SECRET_PIECES)}')
    return ('\n'.join(lines) + '\n').encode('utf-8')


def _file_bytes(path: str, artifact_id: str, *, secret: bool = False) -> bytes:
    if _is_png(path):
        return _png_bytes(artifact_id)
    return _text_bytes(artifact_id, secret=secret)


def _result(job_spec: dict[str, Any], scene: str) -> tuple[dict[str, object], tuple[ArtifactFile, ...]]:
    ids = [step['step_id'] for step in job_spec['input']['steps']]
    paths = {item['artifact_id']: item['path'] for item in job_spec.get('artifacts', [])}
    slots = {step['step_id']: list(step.get('artifact_ids', [])) for step in job_spec['input']['steps']}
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
    secret_written = False
    for index, step_id in enumerate(ids):
        status = statuses[index]
        artifact_ids: list[str] = []
        for artifact_id in slots[step_id]:
            if artifact_id not in paths:
                continue
            artifact_ids.append(artifact_id)
            path = paths[artifact_id]
            secret = scene == 'file-secret' and not secret_written and not _is_png(path)
            if secret:
                secret_written = True
            files.append(ArtifactFile(artifact_id=artifact_id, data=_file_bytes(path, artifact_id, secret=secret)))
        steps.append(_step(step_id, status, _OBSERVED[status], artifact_ids))
    return {
        'format': 'qarness.exec-result/1',
        'verdict': verdict,
        'summary': f'{constants.MOCK_PREFIX} {summary}',
        'steps': steps,
    }, tuple(files)


def _review(job_spec: dict[str, Any], scene: str) -> tuple[dict[str, object], tuple[dict[str, object], ...]]:
    given = job_spec['input']
    steps = given['steps']
    checks = ['matched'] * len(steps)
    result, summary = 'confirmed', '증거가 기대와 같다'
    cause: dict[str, str] | None = None
    short = not job_spec['evidence_refs'] or given['evidence_issues'] or any(s['unavailable_evidence'] for s in steps)
    if scene == 'review-mismatch':
        checks[0] = 'mismatched'
        result, summary = 'verdict_mismatch', '1차 판정과 증거가 어긋난다'
        cause = {'cause': 'tc_defect', 'rationale': f'{constants.MOCK_PREFIX} 단계의 기대 결과가 증거와 맞지 않는다'}
    elif scene != 'review-unread' and short:
        checks = ['insufficient'] * len(steps)
        result, summary = 'insufficient_evidence', '증거가 모자라 판정을 확인할 수 없다'
    output: dict[str, object] = {
        'format': 'qarness.review-result/1',
        'result': result,
        'summary': f'{constants.MOCK_PREFIX} {summary}',
        'steps': [
            {'step_id': step['step_id'], 'check': check, 'note': step['observed']}
            for step, check in zip(steps, checks, strict=True)
        ],
        'cause_suggestion': cause,
    }
    unread = scene == 'review-unread'
    access = tuple(
        {
            'evidence_ref': ref,
            'status': 'unconfirmed' if unread else 'read',
            'source': None if unread else 'provider_event',
        }
        for ref in job_spec['evidence_refs']
    )
    return output, access


def execute(job_spec: dict[str, Any], scene: str) -> Outcome:
    if scene == 'cli-error':
        return Outcome('failed', constants.CLI_ERROR_REASON, None, {})
    observed: str | None = job_spec['requested_model']
    if scene == 'model-unconfirmed':
        observed = None
    elif scene == 'model-mismatch':
        observed = constants.MISMATCHED_MODEL
    if job_spec.get('role') == 'review':
        output, access = _review(job_spec, scene)
        return Outcome('succeeded', None, observed, output, evidence_access=access)
    output, files = _result(job_spec, scene)
    return Outcome('succeeded', None, observed, output, files)


def stopped(job_spec: dict[str, Any], *, confirmed: bool) -> Outcome:
    observed = job_spec['requested_model']
    if not confirmed or job_spec.get('role') == 'review':
        return Outcome('canceled', 'cancel', observed, {})
    ids = [step['step_id'] for step in job_spec['input']['steps']]
    paths = {item['artifact_id']: item['path'] for item in job_spec.get('artifacts', [])}
    slots = {step['step_id']: list(step.get('artifact_ids', [])) for step in job_spec['input']['steps']}
    steps: list[dict[str, object]] = []
    files: list[ArtifactFile] = []
    for index, step_id in enumerate(ids):
        if index == 0:
            artifact_ids = [artifact_id for artifact_id in slots[step_id] if artifact_id in paths]
            files.extend(
                ArtifactFile(artifact_id=artifact_id, data=_file_bytes(paths[artifact_id], artifact_id))
                for artifact_id in artifact_ids
            )
            steps.append(_step(step_id, 'passed', _OBSERVED['passed'], artifact_ids))
        else:
            steps.append(_step(step_id, 'not_run', '중단되어 실행하지 않았다', []))
    output: dict[str, object] = {
        'format': 'qarness.exec-result/1',
        'verdict': 'INCONCLUSIVE',
        'summary': f'{constants.MOCK_PREFIX} 중단되어 첫 단계까지만 확인했다',
        'steps': steps,
    }
    return Outcome('canceled', 'cancel', observed, output, tuple(files))


def restarted(job_spec: dict[str, Any]) -> Outcome:
    return Outcome('outcome_unknown', 'restarted', None, {})
