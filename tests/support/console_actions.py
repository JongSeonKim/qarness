"""Console HTTP requests for cancelling, stopping and cleaning up runs, and the stop display helpers."""

from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import select

from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from tests.support.console_accounts import API

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

type Factory = async_sessionmaker[AsyncSession]


async def cancel_run(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    run_id: str | UUID,
    expected_attempt_no: int = 1,
    *,
    key: str | None = None,
) -> httpx.Response:
    """Send one POST /runs/{id}/cancel request with its attempt number."""
    return await client.post(
        f'{API}/runs/{run_id}/cancel',
        headers=headers | {'Idempotency-Key': key or str(uuid4())},
        json={'expectedAttemptNo': expected_attempt_no},
    )


async def stop_run(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    run_id: str | UUID,
    expected_attempt_no: int = 1,
    *,
    reason: str = 'user stopped the run',
    key: str | None = None,
) -> httpx.Response:
    """Send one POST /runs/{id}/stop request with its attempt number and reason."""
    return await client.post(
        f'{API}/runs/{run_id}/stop',
        headers=headers | {'Idempotency-Key': key or str(uuid4())},
        json={'expectedAttemptNo': expected_attempt_no, 'reason': reason},
    )


async def clean_up_run(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    run_id: str | UUID,
    expected_attempt_no: int = 1,
    *,
    reason: str | None = 'the PC is gone',
    key: str | None = None,
) -> httpx.Response:
    """Send one POST /runs/{id}/cleanup request with its attempt number and reason."""
    return await client.post(
        f'{API}/runs/{run_id}/cleanup',
        headers=headers | {'Idempotency-Key': key or str(uuid4())},
        json={'expectedAttemptNo': expected_attempt_no, 'reason': reason},
    )


async def stop_rows(isolated_db: Factory) -> list[tuple[UUID, str | None, Any, Any]]:
    """Each stored stop request's run, reason, and request and receipt times."""
    async with isolated_db() as db:
        return [
            (row.run_id, row.reason, row.requested_at, row.received_at)
            for row in await db.scalars(select(run_model.Stop))
        ]


async def assignment_closers(isolated_db: Factory) -> list[tuple[str | None, bool]]:
    """Each offer's closer and whether it is closed, in assignment order."""
    async with isolated_db() as db:
        rows = await db.scalars(select(dispatch_model.Assignment).order_by(dispatch_model.Assignment.no))
        return [(row.closed_by, row.closed_at is not None) for row in rows]


async def detail(person: Person, project: UUID, world: Any, run_id: str) -> dict[str, Any]:
    """Read one S7 run detail as the person."""
    response = await person.client.get(
        f'{API}/projects/{project}/execution-view',
        params={'screen': 'S7', 'roundId': world.round_id, 'runId': run_id},
        headers=person.headers,
    )
    assert response.status_code == 200, response.text
    return response.json()['detail']
