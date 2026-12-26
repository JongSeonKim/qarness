"""What the end report of work that ran may say about its steps, and why a run without a verdict ended."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, cast

from backend.app.execution.domain import evidence
from backend.app.execution.domain.job_spec import EVIDENCE_KINDS

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

type Verdict = Literal['PASS', 'FAIL', 'BLOCKED', 'INCONCLUSIVE']
type StepStatus = Literal['passed', 'failed', 'blocked', 'not_run']

# The steps a run counts as done, and the files that are still to come.
STEPS_DONE: tuple[StepStatus, ...] = ('passed', 'failed', 'blocked')
FILES_PENDING = ('declared', 'uploading')

# The causes a PC may give for work that ran. Every other reason it gives is a worker error.
_RAN_CAUSES = frozenset({'login_required', 'model_mismatch', 'timeout', 'output_invalid', 'outcome_unknown'})


@dataclass(frozen=True, slots=True)
class Step:
    step_id: str
    status: StepStatus
    observed: str
    evidence_kinds: tuple[str, ...]
    # The files the PC made for this step.
    artifact_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Output:
    """An execution result in the agreed form."""

    verdict: Verdict
    summary: str
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class Expected:
    """What the specification fixed for one step."""

    criteria_version: int
    slots: Collection[str]


def check_steps(steps: Sequence[Step], expected: Mapping[str, Expected]) -> tuple[Step, ...] | None:
    """The steps as they are stored, or nothing when they do not answer the specification.

    Every step of the specification is answered once. Only a passed or failed step names evidence, from the names of
    the criteria the specification carried, which also give their order. A step that was not run says why, and a file
    goes in a place its step was given.
    """
    if len(steps) != len(expected) or {step.step_id for step in steps} != set(expected):
        return None
    checked: list[Step] = []
    for step in steps:
        fixed = expected[step.step_id]
        kinds = EVIDENCE_KINDS[fixed.criteria_version]
        allowed = set(kinds) if step.status in ('passed', 'failed') else set()
        if (
            not set(step.evidence_kinds) <= allowed
            or (step.status == 'not_run' and not step.observed.strip())
            or not set(step.artifact_ids) <= set(fixed.slots)
        ):
            return None
        checked.append(replace(step, evidence_kinds=tuple(kind for kind in kinds if kind in step.evidence_kinds)))
    return tuple(checked)


@dataclass(frozen=True, slots=True)
class Judgment:
    """What an end report says when its files, if any, are all settled."""

    verdict: Verdict | None = None
    verdict_reason: str | None = None
    cause: str | None = None


def reported_termination(result: object) -> str | None:
    """How a stored end report says the process ended, or nothing when none says."""
    if not isinstance(result, dict):
        return None
    termination = result.get('termination')
    return termination if isinstance(termination, str) else None


def stored_answer(result: Mapping[str, object]) -> tuple[Verdict | None, str]:
    """The verdict and summary of a stored end report, or no verdict when its output is not in the agreed form."""
    output = result.get('output')
    parsed = output if isinstance(output, dict) else {}
    verdict = parsed.get('verdict')
    summary = parsed.get('summary')
    if (
        parsed.get('format') != 'qarness.exec-result/1'
        or verdict not in ('PASS', 'FAIL', 'BLOCKED', 'INCONCLUSIVE')
        or not isinstance(summary, str)
        or not summary
    ):
        return None, ''
    return cast('Verdict', verdict), summary


def normalize_observed_model(value: object) -> str | None:
    """Treat a whitespace-only model name as unconfirmed."""
    return value if isinstance(value, str) and value.strip() else None


def usable_output(*, producer: str, assigned_provider: str, valid_output: bool) -> bool:
    """Whether the report's output is the assigned provider's valid result."""
    return valid_output and producer in (assigned_provider, 'daemon')


def judge(
    *,
    stop_requested: bool,
    producer: str,
    assigned_provider: str,
    observed_model: str | None,
    requested_model: str,
    state: str,
    reason: str | None,
    valid_output: bool,
    verdict: Verdict | None,
    summary: str,
) -> Judgment:
    """The verdict or the reason work that ran ends without one, in the contract's order."""
    foreign = producer not in (assigned_provider, 'daemon')
    other_model = (
        not foreign
        and observed_model is not None
        and evidence.mask_text(observed_model) != evidence.mask_text(requested_model)
    )
    usable = usable_output(producer=producer, assigned_provider=assigned_provider, valid_output=valid_output)
    if stop_requested:
        return Judgment(cause='human_stop')
    if foreign:
        return Judgment(cause='output_invalid')
    if other_model:
        return Judgment(cause='model_mismatch')
    if state in ('start_unknown', 'outcome_unknown'):
        return Judgment(cause='outcome_unknown')
    if state == 'succeeded':
        if not usable:
            return Judgment(cause='output_invalid')
        return Judgment(verdict=verdict, verdict_reason=summary)
    if state == 'timed_out':
        return Judgment(cause='timeout')
    if reason is not None and reason in _RAN_CAUSES:
        return Judgment(cause=reason)
    return Judgment(cause='worker_error')
