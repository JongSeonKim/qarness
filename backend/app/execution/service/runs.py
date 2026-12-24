"""Attempts, the definition they freeze and the work they queue for the requester's PC."""

import secrets
import string

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from backend.app.catalog.service import test_cases
from backend.app.execution.crud import runs as runs_crud
from backend.app.execution.domain import job_spec
from backend.app.execution.domain.job_spec import Agent as Agent  # ruff:ignore[typing-only-first-party-import]
from backend.app.execution.domain.runs import Latest as Latest
from backend.app.execution.domain.runs import next_attempt as next_attempt
from backend.app.execution.model import runs as run_model
from backend.app.guide.service import guides

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession

type Role = Literal['tc', 'review']
type Status = Literal['waiting', 'running', 'recorded', 'aborted']

_TAG_ALPHABET = string.ascii_lowercase + string.digits


@dataclass(frozen=True, slots=True)
class Choice:
    """What one item chose for one role.

    ``error`` says why the named profile cannot be used. A null ``snapshot`` without one means the built-in profile has
    no model yet.
    """

    profile_id: UUID | None
    revision: int | None
    snapshot: dict[str, object] | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    run_id: UUID
    attempt_no: int
    status: Status


@dataclass(frozen=True, slots=True)
class NewRun:
    """Everything a new attempt is made of, apart from the definition it freezes."""

    project_id: UUID
    case_id: UUID
    tc_id: UUID
    attempt_no: int
    requester: UUID
    sut_targets: dict[str, str]
    sut_version: str
    agent: Agent
    tc_profile: dict[str, object]
    review_profile: dict[str, object] | None


async def lock_case(db: AsyncSession, project_id: UUID, round_id: UUID, tc_id: UUID) -> UUID | None:
    return await runs_crud.lock_case(db, project_id, round_id, tc_id)


async def lock_latest(db: AsyncSession, case_id: UUID) -> Latest | None:
    row = await runs_crud.lock_latest_run(db, case_id)
    return Latest(row.attempt, row.status) if row is not None else None


async def _freeze(db: AsyncSession, project_id: UUID, case_id: UUID, tc_id: UUID) -> run_model.Snapshot:
    definition = await test_cases.lock_definition(db, project_id, tc_id)
    steps: list[dict[str, object]] = [
        {'stepNo': step.step_no, 'title': step.title, 'bodyMarkdown': step.body_markdown} for step in definition.steps
    ]
    tools: list[dict[str, object]] = [asdict(tool) | {'id': str(tool.id)} for tool in definition.tools]
    content = {
        'tcRevision': definition.revision,
        'caseKey': definition.key,
        'title': definition.name,
        'overview': definition.outline_markdown,
        'steps': steps,
        'tools': tools,
        'exclusiveRun': definition.exclusive_run,
    }
    row = run_model.Snapshot(
        id=uuid4(),
        case_id=case_id,
        tc_revision=definition.revision,
        case_key=definition.key,
        title=definition.name,
        overview=definition.outline_markdown,
        steps=steps,
        tools=tools,
        exclusive_run=definition.exclusive_run,
        digest=bytes.fromhex(job_spec.fingerprint(content)),
    )
    await runs_crud.insert_snapshot(db, row)
    return row


def _case(snapshot: run_model.Snapshot) -> job_spec.Case:
    return job_spec.Case(
        key=snapshot.case_key,
        title=snapshot.title,
        overview=snapshot.overview,
        steps=tuple(
            job_spec.Step(cast('int', step['stepNo']), str(step['title']), str(step['bodyMarkdown']))
            for step in snapshot.steps
        ),
        tools=tuple(
            job_spec.Tool(
                str(tool['name']),
                str(tool['purpose']),
                bool(tool['requires_browser_session']),
                str(tool['body_markdown']),
            )
            for tool in snapshot.tools
        ),
    )


async def queue(db: AsyncSession, new: NewRun, *, now: datetime) -> UUID:
    """Add one waiting attempt and its work; the first attempt of a case freezes the definition.

    The caller holds the requester's account lock and the round, case and latest run locks.
    """
    snapshot = await runs_crud.find_snapshot(db, new.case_id)
    if snapshot is None:
        snapshot = await _freeze(db, new.project_id, new.case_id, new.tc_id)
    run = run_model.Run(
        id=uuid4(),
        case_id=new.case_id,
        snapshot_id=snapshot.id,
        attempt=new.attempt_no,
        run_tag=''.join(secrets.choice(_TAG_ALPHABET) for _ in range(8)),
        requester_id=new.requester,
        status='waiting',
        version=1,
    )
    case = _case(snapshot)
    criteria = job_spec.Criteria(*await guides.evidence_rule(db))
    spec = job_spec.exec_spec(
        requester_ref=str(new.requester),
        case=case,
        sut_targets=new.sut_targets,
        sut_version=new.sut_version,
        agent=new.agent,
        criteria=criteria,
    )
    await runs_crud.insert_run(
        db,
        run,
        [
            run_model.RunStep(run_id=run.id, step_id=str(step.step_no), criteria_version=criteria.revision)
            for step in case.steps
        ],
        [
            run_model.RunProfile(run_id=run.id, role=role, owner_id=new.requester, snapshot=profile)
            for role, profile in (('tc', new.tc_profile), ('review', new.review_profile))
        ],
        run_model.Job(
            id=uuid4(),
            run_id=run.id,
            owner_id=new.requester,
            role='tc',
            spec=spec,
            spec_fingerprint=job_spec.fingerprint(spec),
            # The requester's account lock serializes everyone who numbers this queue.
            queue_no=await runs_crud.next_queue_no(db, new.requester),
            queued_at=now,
            state='queued',
        ),
    )
    return run.id


async def round_attempts(db: AsyncSession, round_id: UUID) -> dict[UUID, list[Attempt]]:
    """Each TC's attempts in the round, in attempt order."""
    found: dict[UUID, list[Attempt]] = {}
    for tc_id, run_id, attempt_no, status in await runs_crud.round_runs(db, round_id):
        found.setdefault(tc_id, []).append(Attempt(run_id, attempt_no, cast('Status', status)))
    return found


async def save_choices(db: AsyncSession, item_id: UUID, owner: UUID, choices: dict[Role, Choice]) -> None:
    await runs_crud.insert_request_profiles(
        db,
        [
            run_model.RequestProfile(
                item_id=item_id,
                role=role,
                owner_id=owner,
                profile_id=choice.profile_id,
                revision=choice.revision,
                snapshot=choice.snapshot,
                error=choice.error,
            )
            for role, choice in choices.items()
        ],
    )


async def read_choices(db: AsyncSession, item_id: UUID) -> dict[Role, Choice]:
    return {
        cast('Role', row.role): Choice(row.profile_id, row.revision, row.snapshot, row.error)
        for row in await runs_crud.request_profiles(db, item_id)
    }
