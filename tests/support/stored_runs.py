"""Store what makes an accepted run read as some phase, without a PC saying it."""

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import select

from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

type Factory = async_sessionmaker[AsyncSession]


def stored_offer(job_id: UUID, person: Person, no: int, **changes: Any) -> dispatch_model.Assignment:
    """One offer of the job to the person's PC."""
    return dispatch_model.Assignment(
        job_id=job_id,
        no=no,
        device_id=person.device_id,
        generation=person.generation,
        device_name='Desk',
        os='macos',
        arch='arm64',
        profile_id=uuid4(),
        revision=1,
        provider='claude',
        requested_model='mock-exec',
        **changes,
    )


async def place_run(
    isolated_db: Factory,
    person: Person,
    run_id: UUID,
    phase: str,
    *,
    returned: int = 0,
    since: datetime | None = None,
) -> None:
    """Store what makes an accepted run read as this phase.

    ``returned`` earlier offers of the job were taken back, and ``since`` is when it was queued or allowed to start.
    """
    now = since or person.clock[0]
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job).where(run_model.Job.run_id == run_id))).one()
        run = await db.get_one(run_model.Run, run_id)
        db.add_all(stored_offer(job.id, person, no, closed_at=now, closed_by='server') for no in range(1, returned + 1))
        if since is not None:
            job.queued_at = since
        if phase == 'queued':
            return
        if phase in {'recorded', 'aborted'}:
            run.status, run.ended_at, job.state = phase, now, 'terminal'
            return
        no = returned + 1
        db.add(stored_offer(job.id, person, no, daemon_state='start_pending' if phase == 'reserved' else None))
        if phase in {'offered', 'reserved'}:
            job.state = 'assigned'
            return
        await db.flush()
        run.status = 'running'
        # An end report leaves the job terminal while the run stays open for its files or its exit.
        job.state = 'terminal' if phase in {'finishing', 'exit_unconfirmed'} else 'running'
        exit_state = {'finishing': 'confirmed', 'exit_unconfirmed': 'unconfirmed'}.get(phase)
        db.add(
            dispatch_model.Launch(
                id=uuid4(),
                job_id=job.id,
                assignment_no=no,
                approved_at=now,
                started_at=None if phase == 'starting' else now,
                exit_state=exit_state,
                exit_confirmed_at=now if exit_state == 'confirmed' else None,
            )
        )
        if phase == 'stopping':
            db.add(run_model.Stop(run_id=run_id, actor_id=person.owner_id, requested_at=now))
