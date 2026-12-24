"""The task the PC receives for one TC run, in the form of the PC control contract's ``JobSpec``."""

import json

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

# The places each step may put files in: two pictures and one text.
_STEP_SLOTS = (('1', 'png'), ('2', 'png'), ('t', 'txt'))

# The names a result may use under each revision of the evidence criteria, in the order they are stored and shown.
# A new revision of the criteria is deployed together with its names.
EVIDENCE_KINDS: Mapping[int, tuple[str, ...]] = {1: ('state', 'response', 'presence')}

# The part of the instructions that ships with the code, because it has to match the result format.
_RULES = """# 실행 규칙

- 입력의 `sut`에 적힌 주소만 사용한다. 주소를 추측하거나 다른 곳에 접속하지 않는다.
- 결과가 불명확한 외부 동작(등록, 결제, 발송 등)을 자동으로 반복하지 않는다.
- 로그인 정보를 찾거나 만들거나 입력하지 않는다. 로그인이 필요한 단계는 `blocked`, 이후 단계는 `not_run`으로 적고
  판정을 `BLOCKED`로 낸다.
- SUT에 진입하지 못하면 해당 단계를 `blocked`, 이후 단계를 `not_run`과 그 사유로 적고 판정을 `BLOCKED`로 낸다.
- 각 단계를 순서대로 수행한다. 단계의 `body`에는 하는 방법과 확인할 내용이 섞여 있을 수 있다. 확인할 내용만 가려
  기대 결과로 삼는다. 조작을 마친 것을 통과의 근거로 쓰지 않는다.
- 확인할 내용이 없는 단계에서는 기대 결과를 지어내지 않고, 판정을 `PASS` 대신 `INCONCLUSIVE`로 낸다.
- 조작하기 전에 기대 결과가 이미 성립해 있던 단계는 `not_run`과 사유로 적고 판정을 `INCONCLUSIVE`로 낸다.
- 기대 결과를 모두 직접 관찰한 단계만 `passed`로 적는다. 모든 단계가 `passed`이고 필요한 증거를 남긴 경우에만
  `PASS`를 낸다.

# 결과 형식

- `format`은 `qarness.exec-result/1`이다. `verdict`(`PASS`, `FAIL`, `BLOCKED`, `INCONCLUSIVE`), `summary`, `steps`를
  적는다.
- `steps`에는 입력의 모든 `step_id`를 한 번씩 적는다. 항목은 `step_id`, `status`(`passed`, `failed`, `blocked`,
  `not_run`), 관찰한 내용 `observed`, `evidence_kinds`, `artifact_ids`다. `blocked`와 `not_run`의 `evidence_kinds`는
  비운다. `not_run`은 `observed`에 사유를 적는다.
- 증거 파일은 그 단계의 `artifact_ids` 자리에만 만들고, 실제로 만든 것만 결과에 적는다. 필요한 증거를 남기지 못했으면
  `evidence_issues`에 적는다. 필요한 증거를 남기지 못해 판정이 달라졌으면 `summary`에도 그 사실을 쓴다.
"""


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    purpose: str
    needs_browser: bool
    body: str


@dataclass(frozen=True, slots=True)
class Step:
    step_no: int
    title: str
    body: str


@dataclass(frozen=True, slots=True)
class Case:
    """What a run copies from the first snapshot of its round case."""

    key: str
    title: str
    overview: str
    steps: tuple[Step, ...]
    tools: tuple[Tool, ...]


@dataclass(frozen=True, slots=True)
class Criteria:
    """One revision of the evidence criteria."""

    revision: int
    body: str


def instructions(criteria: Criteria) -> str:
    """The rules and result format, the names the revision allows and then its criteria as written."""
    kinds = '·'.join(f'`{kind}`' for kind in EVIDENCE_KINDS[criteria.revision])
    named = f'- `evidence_kinds`에는 {kinds}만 쓰고, 맞는 것이 없으면 빈 배열로 둔다.\n'
    return f'{_RULES}{named}\n{criteria.body}'


@dataclass(frozen=True, slots=True)
class Agent:
    """The requested profile under the names the PC uses."""

    provider: str
    model: str
    effort: str
    profile_id: str
    revision: int


def declared_paths(spec: dict[str, object]) -> dict[str, str]:
    """The path of each file the specification gave a place, by artifact ID."""
    entries = cast('list[dict[str, object]]', spec.get('artifacts', []))
    return {str(entry['artifact_id']): str(entry['path']) for entry in entries}


def exec_spec(
    *,
    requester_ref: str,
    case: Case,
    sut_targets: Mapping[str, str],
    sut_version: str,
    agent: Agent,
    criteria: Criteria,
) -> dict[str, object]:
    """Build the specification of one TC run. It carries no account, key, credential or deadline."""
    steps: list[dict[str, object]] = []
    artifacts: list[dict[str, str]] = []
    for step in case.steps:
        slots = [(f's{step.step_no}-{name}', suffix) for name, suffix in _STEP_SLOTS]
        artifacts.extend({'artifact_id': slot, 'path': f'out/{slot}.{suffix}'} for slot, suffix in slots)
        steps.append({
            'step_id': str(step.step_no),
            'title': step.title,
            'body': step.body,
            'artifact_ids': [slot for slot, _ in slots],
        })
    task: dict[str, object] = {
        'format': 'qarness.exec/1',
        'case_key': case.key,
        'title': case.title,
        'instructions': instructions(criteria),
        'sut': {'targets': dict(sut_targets), 'version': sut_version},
        'steps': steps,
    }
    if case.overview:
        task['overview'] = case.overview
    if case.tools:
        task['tools'] = _tools(case.tools)
    return {
        'requester_ref': requester_ref,
        'role': 'exec',
        'input': task,
        'provider': agent.provider,
        'requested_model': agent.model,
        'effort': agent.effort,
        'config_version': f'{agent.profile_id}:{agent.revision}',
        'artifacts': artifacts,
    }


def _tools(tools: Sequence[Tool]) -> list[dict[str, object]]:
    return [
        {'name': tool.name, 'purpose': tool.purpose, 'needs_browser': tool.needs_browser, 'body': tool.body}
        for tool in tools
    ]


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def fingerprint(spec: Mapping[str, object]) -> str:
    """The fingerprint the PC and the server compare before a run may start."""
    return sha256(canonical(spec)).hexdigest()
