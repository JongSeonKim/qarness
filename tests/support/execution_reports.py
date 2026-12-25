"""Task start, progress and result helpers shared by console execution tests."""

import asyncio

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import select, text, update

from backend.app.console.model.changes import Change
from backend.app.execution.domain import job_spec
from backend.app.execution.model import results as result_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round
from backend.app.review.model.attempts import ReviewAttempt
from tests.support.console_execution import World, claim_work, queued_world, send_control

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.support.console_execution import Factory
    from tests.support.daemon_person import Person

_STARTED = '2026-12-23T01:00:30.000Z'


def task_key(given: dict[str, Any]) -> dict[str, Any]:
    """Name the offer by its task, attempt and assignment generation."""
    return {name: given[name] for name in ('task_id', 'attempt_id', 'dispatch_gen')}


async def start_task(person: Person, given: dict[str, Any], *, request_id: str | None = None, **changes: Any) -> Any:
    """Send a start request for the offered task, optionally changing its fields."""
    body = task_key(given) | {'spec_fingerprint': job_spec.fingerprint(given['job_spec'])} | changes
    return await send_control(person, 'tasks.start', body, request_id=request_id)


def ended_report(given: dict[str, Any], *, state: str = 'failed', reason: str = 'grant_lost') -> dict[str, Any]:
    """The report of a task that started nothing."""
    return task_key(given) | {
        'seq': 3,
        'state': state,
        'stage': 'prepare',
        'producer': 'daemon',
        'observed_at': '2026-12-23T01:00:38.000Z',
        'role': 'exec',
        'started_at': None,
        'termination': 'not_started',
        'reason': reason,
        'requested_model': given['job_spec']['requested_model'],
        'observed_model': None,
        'model_source': 'unconfirmed',
        'applied_config_version': None,
        'output': {},
    }


def held_report(given: dict[str, Any], *, state: str = 'start_pending', seq: int = 2) -> dict[str, Any]:
    """Report the offer as held, by default before it is granted."""
    fingerprint = job_spec.fingerprint(given['job_spec'])
    return task_key(given) | {'state': state, 'seq': seq, 'spec_fingerprint': fingerprint}


async def given_offer(person: Person, project: UUID) -> tuple[World, dict[str, Any]]:
    """One queued run, offered to the person's PC."""
    world = await queued_world(person, project)
    [given] = await claim_work(person)
    return world, given


async def granted_run(person: Person, project: UUID) -> tuple[World, dict[str, Any]]:
    """One run of a TC with two steps, allowed to start."""
    world, given = await given_offer(person, project)
    assert (await start_task(person, given, request_id='start'))['body'] == {'granted': True}
    return world, given


async def run_rows(isolated_db: Factory) -> list[tuple[str, int, bool]]:
    """Each run's status, version and whether it has ended, in attempt order."""
    async with isolated_db() as db:
        rows = await db.scalars(select(run_model.Run).order_by(run_model.Run.attempt))
        return [(row.status, row.version, row.ended_at is not None) for row in rows]


async def run_state(isolated_db: Factory) -> tuple[str, str | None, str | None, bool]:
    """Return the one run's status, verdict, reason and whether it ended."""
    async with isolated_db() as db:
        row = (await db.scalars(select(run_model.Run))).one()
        return row.status, row.verdict, row.reason, row.ended_at is not None


async def closure_rows(isolated_db: Factory) -> list[tuple[str, UUID | None, str | None]]:
    """Return each closure's cause, actor and reason."""
    async with isolated_db() as db:
        return [(row.cause, row.actor_id, row.reason) for row in await db.scalars(select(run_model.Closure))]


async def project_signals(isolated_db: Factory) -> list[str]:
    """Return the project-scope change signal types in sequence."""
    async with isolated_db() as db:
        return list(await db.scalars(select(Change.type).where(Change.scope == 'project').order_by(Change.seq)))


async def finalize_rounds(person: Person) -> None:
    """Finalize every round under its lock."""
    async with person.sessions.begin() as db:
        await db.execute(select(Round.id).with_for_update())
        await db.execute(update(Round).values(status='finalized'))


async def finalize_change(  # ruff:ignore[unused-async]
    person: Person, _project: UUID, _administrator: UUID
) -> Callable[[], Coroutine[Any, Any, Any]]:
    """Return the change that finalizes the person's rounds."""

    async def change() -> None:
        await finalize_rounds(person)

    return change


async def while_round_held[T](
    isolated_db: Factory,
    round_id: str,
    send: Callable[[], Coroutine[Any, Any, T]],
    change: Callable[[AsyncSession], Coroutine[Any, Any, None]],
) -> T:
    """Let ``send`` wait for the round's lock, make ``change`` under that lock, and let both commit."""
    blocked = text('SELECT exists(SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))')
    async with asyncio.timeout(20):
        async with isolated_db.begin() as holder:
            await holder.execute(select(Round.id).where(Round.id == UUID(round_id)).with_for_update())
            pid = await holder.scalar(text('SELECT pg_backend_pid()'))
            sending = asyncio.ensure_future(send())
            async with isolated_db() as watch:
                while not await watch.scalar(blocked, {'pid': pid}):
                    assert not sending.done()
                    await asyncio.sleep(0.01)
                    await watch.rollback()
            await change(holder)
        return await sending


async def review_attempts(isolated_db: Factory) -> list[tuple[str, str | None, bool, bytes]]:
    """Return each review attempt's state, end reason, initial flag and seal hash."""
    async with isolated_db() as db:
        rows = await db.scalars(select(ReviewAttempt))
        return [(row.state, row.end_reason, row.initial, row.seal_hash) for row in rows]


async def seal_records(isolated_db: Factory) -> list[tuple[list[dict[str, object]], bytes]]:
    """Return each seal's items and manifest hash."""
    async with isolated_db() as db:
        return [(row.items, row.manifest_hash) for row in await db.scalars(select(result_model.Seal))]


def progress_report(given: dict[str, Any], seq: int = 3, *, state: str = 'running', **changes: Any) -> dict[str, Any]:
    """Build a progress report for the offer."""
    body = task_key(given) | {
        'seq': seq,
        'state': state,
        'stage': 'execute' if state == 'running' else 'prepare',
        'producer': 'daemon',
        'observed_at': _STARTED,
    }
    if state == 'running':
        body |= {'started_at': _STARTED, 'applied_config_version': given['job_spec']['config_version']}
    return body | changes


def step_body(step_id: str, status: str = 'passed', **changes: Any) -> dict[str, Any]:
    """Build one output step entry."""
    step = {'step_id': step_id, 'status': status, 'observed': f'seen {step_id}', 'evidence_kinds': []}
    return step | {'artifact_ids': []} | changes


def output_body(*steps: dict[str, Any], verdict: str = 'PASS', **changes: Any) -> dict[str, Any]:
    """Build an execution result with the given steps and verdict."""
    output = {'format': 'qarness.exec-result/1', 'verdict': verdict, 'summary': 'all as expected'}
    return output | {'steps': list(steps) or [step_body('1'), step_body('2')]} | changes


def ran_report(given: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """The end report of work that ran and succeeded."""
    spec = given['job_spec']
    return (
        task_key(given)
        | {
            'seq': 4,
            'state': 'succeeded',
            'stage': 'execute',
            'producer': 'claude_code',
            'observed_at': '2026-12-23T01:00:50.000Z',
            'role': 'exec',
            'started_at': _STARTED,
            'termination': 'confirmed',
            'reason': None,
            'requested_model': spec['requested_model'],
            'observed_model': spec['requested_model'],
            'model_source': 'provider_event',
            'applied_config_version': spec['config_version'],
            'output': output_body(),
        }
        | changes
    )


def unconfirmed_report(
    given: dict[str, Any],
    *,
    state: str = 'outcome_unknown',
    reason: str = 'restarted',
    seq: int = 4,
    **changes: Any,
) -> dict[str, Any]:
    """The end report of work whose exit the PC could not confirm."""
    return ran_report(
        given,
        seq=seq,
        state=state,
        stage='report',
        producer='daemon',
        termination='unconfirmed',
        reason=reason,
        observed_model=None,
        model_source='unconfirmed',
        output={},
        **changes,
    )


def late_confirmation(given: dict[str, Any], result_seq: int, *, observed_at: str) -> dict[str, Any]:
    """One termination update naming the stored result and when its exit was observed."""
    return task_key(given) | {
        'result_seq': result_seq,
        'termination': 'confirmed',
        'observed_at': observed_at,
    }


def confirmation_body(*updates: dict[str, Any]) -> dict[str, Any]:
    """A reconcile body that holds no task and carries only these termination updates."""
    return {'held_task_ids': [], 'held': [], 'termination_updates': list(updates)}
