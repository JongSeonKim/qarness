"""What an end report of work that ran leaves behind, and the verdict or the cause it ends its run with.

The caller holds the locks of ``launches``. A run is concluded once no file its report lists is still to come: the
files are sealed and the run gets the PC's verdict or, when none can stand, the reason it ends without one. A run
whose end was confirmed keeps a seal even when it ends without a verdict.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from backend.app.execution.crud import artifacts as artifacts_crud
from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import launches as launches_crud
from backend.app.execution.crud import results as results_crud
from backend.app.execution.domain import artifacts as artifact_rules
from backend.app.execution.domain import evidence
from backend.app.execution.domain import results as rules
from backend.app.execution.domain.results import Output as Output  # ruff:ignore[typing-only-first-party-import]
from backend.app.execution.domain.results import Step as Step
from backend.app.execution.model import results as result_model
from backend.app.execution.service.dispatch import Ending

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
    stop_requested: bool = False
    stop_actor_id: UUID | None = None
    stop_reason: str | None = None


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
    # Set when the run ended without a verdict.
    ending: Ending | None = None


def ran_of(found: Any) -> Ran:
    """The launch of an offer read together with its launch, run and stop request."""
    assert found.launch_id is not None
    return Ran(
        job_id=found.job_id,
        assignment_no=found.no,
        run_id=found.run_id,
        requester_id=found.requester_id,
        launch_id=found.launch_id,
        cli_version=found.cli_version,
        profile_id=found.profile_id,
        requested_model=found.requested_model,
        stop_requested=found.stop_run_id is not None,
        stop_actor_id=found.stop_actor_id,
        stop_reason=found.stop_reason,
    )


def _applied_revision(config_version: str | None, profile_id: UUID) -> int | None:
    """The revision in ``{profile}:{revision}``, if the PC applied the profile it was asked to."""
    profile, _, revision = (config_version or '').rpartition(':')
    if profile != str(profile_id) or not (revision.isascii() and revision.isdigit()) or len(revision) > 9:
        return None
    return int(revision) or None


def _normalize_observed_model(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


async def _observe(
    db: AsyncSession, ran: Ran, *, applied_config_version: str | None, observed_model: str | None
) -> None:
    await results_crud.insert_observation(
        db,
        result_model.ModelObservation(
            launch_id=ran.launch_id,
            cli_version=ran.cli_version,
            applied_revision=_applied_revision(applied_config_version, ran.profile_id),
            observed_model=observed_model,
            source='unknown' if observed_model is None else 'provider_event',
        ),
    )


async def seal_items(db: AsyncSession, ran: Ran) -> tuple[list[dict[str, object]], bytes]:
    """The files of the result in artifact ID order, and the digest of their canonical JSON."""
    rows = await artifacts_crud.artifacts(db, ran.job_id, ran.assignment_no)
    evidence_rows = await artifacts_crud.evidence_for_run(db, ran.run_id)
    items: list[dict[str, object]] = []
    for row in rows:
        assert row.state in artifact_rules.SETTLED
        if row.state == 'registered':
            stored = evidence_rows[row.artifact_id]
            items.append({
                'artifact_id': row.artifact_id,
                'step_id': row.step_id,
                'state': 'registered',
                'bytes': stored.bytes,
                'sha256': stored.sha256.hex(),
            })
        else:
            assert row.reason is not None
            items.append({
                'artifact_id': row.artifact_id,
                'step_id': row.step_id,
                'state': row.state,
                'reason': row.reason,
            })
    return artifact_rules.seal_manifest(items)


async def _conclude(db: AsyncSession, ran: Ran, judgment: rules.Judgment, *, now: datetime) -> Taken:
    items, seal_hash = await seal_items(db, ran)
    transition = 'verdict_sealed' if judgment.verdict is not None else 'ended_without_verdict'
    if artifact_rules.seal_row('confirmed', transition):
        await results_crud.insert_seal(
            db, result_model.Seal(launch_id=ran.launch_id, manifest_hash=seal_hash, items=items, sealed_at=now)
        )
    if judgment.verdict is not None:
        version = await results_crud.record_verdict(
            db,
            ran.run_id,
            verdict=judgment.verdict,
            reason=evidence.mask_text(judgment.verdict_reason or ''),
            now=now,
        )
        return Taken(version, ended=True, judged=Judged(ran.run_id, ran.requester_id, seal_hash))
    assert judgment.cause is not None
    human_stop = judgment.cause == 'human_stop'
    version = await launches_crud.abort_run(
        db,
        ran.run_id,
        cause=judgment.cause,
        now=now,
        actor_id=ran.stop_actor_id if human_stop else None,
        reason=ran.stop_reason if human_stop else None,
    )
    ending = Ending(ran.requester_id, judgment.cause, ran.stop_requested)
    return Taken(version, ended=True, judged=None, ending=ending)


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
    assigned_provider = str(spec['provider'])
    foreign = report.producer not in (assigned_provider, 'daemon')
    observed_model = None if foreign else _normalize_observed_model(report.observed_model)
    stored_model = evidence.mask_text(observed_model) if observed_model is not None else None
    steps = await _check_output(db, ran, spec, None if foreign else report.output)
    await _observe(db, ran, applied_config_version=report.applied_config_version, observed_model=stored_model)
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

    valid = steps is not None
    judgment = rules.judge(
        stop_requested=ran.stop_requested,
        producer=report.producer,
        assigned_provider=assigned_provider,
        observed_model=stored_model,
        requested_model=ran.requested_model,
        state=report.state,
        reason=report.reason,
        valid_output=valid,
        verdict=report.output.verdict if report.output is not None and valid else None,
        summary=report.output.summary if report.output is not None and valid else '',
    )
    return await _conclude(db, ran, judgment, now=now)


async def take_unconfirmed(db: AsyncSession, ran: Ran, report: Report) -> int:
    """Record an end the PC could not confirm, without using its output or observed model.

    The run stays running, its slot held and the offer open until a later confirmation ends it.
    """
    await _observe(db, ran, applied_config_version=report.applied_config_version, observed_model=None)
    return await dispatch_crud.bump_run(db, ran.run_id)


async def conclude_files(
    db: AsyncSession, ran: Ran, result: dict[str, object], *, assigned_provider: str, now: datetime
) -> Taken:
    """Conclude a run once every file its stored valid result lists is settled."""
    verdict, summary = rules.stored_answer(result)
    reason = result.get('reason')
    judgment = rules.judge(
        stop_requested=ran.stop_requested,
        producer=str(result.get('producer') or ''),
        assigned_provider=assigned_provider,
        observed_model=_normalize_observed_model(result.get('observed_model')),
        requested_model=ran.requested_model,
        state=str(result.get('state') or ''),
        reason=reason if isinstance(reason, str) else None,
        valid_output=verdict is not None,
        verdict=verdict,
        summary=summary,
    )
    return await _conclude(db, ran, judgment, now=now)
