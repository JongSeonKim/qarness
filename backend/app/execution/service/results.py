"""What an end report of work that ran leaves behind, and the verdict or the cause it ends its run with.

The caller holds the locks of ``launches``. A run is concluded once no file its report lists is still to come: the
files are sealed and the run gets the PC's verdict or, when none can stand, the reason it ends without one. Only a
verdict has a seal.
"""

from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, cast

from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.crud import results as results_crud
from backend.app.execution.domain import evidence, job_spec
from backend.app.execution.domain import results as rules
from backend.app.execution.domain.results import Output as Output  # ruff:ignore[typing-only-first-party-import]
from backend.app.execution.domain.results import Step as Step
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class Ran:
    """One launch whose end the PC reported, with what was asked of it."""

    job_id: UUID
    assignment_no: int
    run_id: UUID
    requester_id: UUID
    launch_id: UUID
    # The requested CLI's version as the PC had reported it when the start was allowed.
    cli_version: str | None
    profile_id: UUID
    requested_model: str


@dataclass(frozen=True, slots=True)
class Report:
    """What the PC said happened."""

    # The CLI that made the report, under the name the PC uses, or ``daemon``.
    producer: str
    state: str
    reason: str | None
    # Only a model the CLI itself reported.
    observed_model: str | None
    applied_config_version: str | None
    # None when it is not an execution result in the agreed form.
    output: Output | None


@dataclass(frozen=True, slots=True)
class Judged:
    """A verdict recorded in this transaction, and the seal of the evidence it stands on."""

    run_id: UUID
    requester_id: UUID
    seal_hash: bytes


@dataclass(frozen=True, slots=True)
class Taken:
    run_version: int
    # Whether the run is over; otherwise it keeps running until the listed files are in.
    ended: bool
    judged: Judged | None


def _applied_revision(config_version: str | None, profile_id: UUID) -> int | None:
    """The revision in ``{profile}:{revision}``, if the PC applied the profile it was asked to."""
    profile, _, revision = (config_version or '').rpartition(':')
    if profile != str(profile_id) or not (revision.isascii() and revision.isdigit()) or len(revision) > 9:
        return None
    return int(revision) or None


async def _check_output(
    db: AsyncSession, ran: Ran, spec: dict[str, object], output: Output | None
) -> tuple[rules.Step, ...] | None:
    if output is None:
        return None
    task = cast('dict[str, list[dict[str, object]]]', spec['input'])
    slots = {str(step['step_id']): cast('list[str]', step['artifact_ids']) for step in task['steps']}
    expected = {
        step_id: rules.Expected(version, slots.get(step_id, ()))
        for step_id, version in (await results_crud.step_criteria(db, ran.run_id)).items()
    }
    return rules.check_steps(output.steps, expected)


async def take(db: AsyncSession, ran: Ran, report: Report, *, now: datetime) -> Taken:
    """Record the model and the steps, and end the run unless files are still to come."""
    spec = await dispatch_crud.job_spec(db, ran.job_id)
    # What another CLI made is not a result of the assigned one: neither its output nor the model it names is used.
    foreign = report.producer not in (spec['provider'], 'daemon')
    observed_model = None if foreign else report.observed_model
    if observed_model is not None and not observed_model.strip():
        observed_model = None
    stored_model = evidence.mask_text(observed_model) if observed_model is not None else None
    steps = await _check_output(db, ran, spec, None if foreign else report.output)
    await results_crud.insert_observation(
        db,
        result_model.ModelObservation(
            launch_id=ran.launch_id,
            cli_version=ran.cli_version,
            applied_revision=_applied_revision(report.applied_config_version, ran.profile_id),
            observed_model=stored_model,
            source='unknown' if observed_model is None else 'provider_event',
        ),
    )
    files: list[result_model.Artifact] = []
    for step in steps or ():
        # The PC says one text per step: what it saw, or for a step it did not run why not.
        told = 'reason' if step.status == 'not_run' else 'observation'
        await results_crud.set_step_result(
            db,
            ran.run_id,
            step.step_id,
            {
                'outcome': step.status,
                told: evidence.mask_text(step.observed),
                'evidenceKinds': list(step.evidence_kinds),
            },
        )
        files.extend(
            result_model.Artifact(
                job_id=ran.job_id,
                assignment_no=ran.assignment_no,
                artifact_id=artifact_id,
                step_id=step.step_id,
                state='declared',
            )
            for artifact_id in step.artifact_ids
        )
    if files:
        # A model other than the requested one stays in the stored report, from which the run is concluded once the
        # files are in, and keeps it from getting a verdict then.
        await results_crud.insert_artifacts(db, files)
        return Taken(await dispatch_crud.bump_run(db, ran.run_id), ended=False, judged=None)

    cause = rules.abort_cause(
        report.state,
        report.reason,
        foreign=foreign,
        mismatched=observed_model is not None and observed_model != ran.requested_model,
        answered=steps is not None,
    )
    if cause is not None:
        version = await launches_crud.end_run(db, ran.run_id, now)
        await launches_crud.insert_closure(db, run_model.Closure(run_id=ran.run_id, at=now, cause=cause))
        return Taken(version, ended=True, judged=None)
    assert report.output is not None  # Without a valid result there is a cause.
    items: list[dict[str, object]] = []
    seal_hash = sha256(job_spec.canonical(items)).digest()
    await results_crud.insert_seal(
        db, result_model.Seal(launch_id=ran.launch_id, manifest_hash=seal_hash, items=items, sealed_at=now)
    )
    version = await results_crud.record_verdict(
        db, ran.run_id, verdict=report.output.verdict, reason=evidence.mask_text(report.output.summary), now=now
    )
    return Taken(version, ended=True, judged=Judged(ran.run_id, ran.requester_id, seal_hash))
