from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from backend.app.execution.crud import rounds as rounds_crud
from backend.app.execution.model import rounds as round_model
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    from backend.database import AsyncSession


@dataclass(frozen=True)
class Summary:
    round_id: UUID
    round_no: int
    name: str | None
    created_by: UUID
    created_at: datetime
    last_activity_at: datetime
    assignee_ids: list[UUID]
    assignee_version: int
    tc_count: int
    sut_version: str
    sut_urls: dict[str, str]
    phase: str
    version: int
    account_targets: list[str]


async def read(
    db: AsyncSession,
    project_id: UUID,
    search: str,
    round_id: UUID | None,
    *,
    ids: Collection[UUID] | None = None,
    round_no: int | None = None,
) -> list[Summary]:
    rows = await rounds_crud.read(db, project_id, search.strip(), round_id, ids, round_no=round_no)
    if not rows:
        if round_id or round_no:
            raise ContractFailureError('NOT_FOUND')
        return []
    teams = await rounds_crud.assignees(db, project_id, [r.id for r, _ in rows])
    return [
        Summary(
            r.id,
            r.no,
            r.name,
            r.created_by,
            r.created_at,
            r.last_activity_at,
            teams[r.id],
            r.assignee_version,
            n,
            r.sut_version,
            r.sut_urls,
            r.status,
            r.version,
            sorted(r.account_snapshot_ref),
        )
        for r, n in rows
    ]


async def recent_ids(db: AsyncSession, project_id: UUID, limit: int) -> list[UUID]:
    return await rounds_crud.recent_ids(db, project_id, limit)


async def in_progress_ids(db: AsyncSession, project_id: UUID, limit: int) -> tuple[list[UUID], int]:
    """The newest in-progress rounds of the project and how many there are in all."""
    return await rounds_crud.in_progress_ids(db, project_id, limit)


async def numbers(db: AsyncSession, ids: Collection[UUID]) -> dict[UUID, int]:
    return await rounds_crud.numbers(db, ids) if ids else {}


async def project_for_replay(db: AsyncSession, round_id: UUID, scope: list[UUID] | None) -> UUID:
    project = await rounds_crud.project(db, round_id, scope)
    if project is None:
        raise ContractFailureError('NOT_FOUND')
    return project


async def case_ids(db: AsyncSession, project_id: UUID, round_id: UUID) -> set[UUID]:
    return await rounds_crud.case_ids(db, project_id, round_id)


async def create(
    db: AsyncSession,
    project_id: UUID,
    *,
    actor: UUID,
    name: str | None,
    urls: dict[str, str],
    version: str,
    refs: dict[str, str],
    users: list[UUID],
    cases: list[UUID],
    now: datetime,
    profiles: dict[str, UUID] | None = None,
) -> tuple[UUID, int]:
    row = round_model.Round(
        id=uuid4(),
        project_id=project_id,
        no=await rounds_crud.next_number(db, project_id),
        created_by=actor,
        created_at=now,
        last_activity_at=now,
        name=name,
        sut_urls=urls,
        sut_version=version,
        account_snapshot_ref=refs,
        assignee_version=1,
        version=1,
        status='in_progress',
    )
    await rounds_crud.insert(db, row, users, cases)
    rounds_crud.insert_profiles(db, row.id, actor, profiles or {})
    return row.id, row.no


async def profile_choices(db: AsyncSession, round_id: UUID, owner: UUID) -> dict[str, UUID]:
    """The added profiles the owner chose for this round, by role; other people have their own."""
    return {row.role: row.profile_id for row in await rounds_crud.profiles(db, round_id, owner)}


async def choose_profile(db: AsyncSession, round_id: UUID, owner: UUID, role: str, profile_id: UUID | None) -> None:
    """Replace the owner's choice for one role; none goes back to the built-in default."""
    await rounds_crud.delete_profile(db, round_id, owner, role)
    if profile_id is not None:
        rounds_crud.insert_profiles(db, round_id, owner, {role: profile_id})


async def lock_affected(db: AsyncSession, user: UUID, *, shared: Collection[UUID] = ()) -> list[tuple[UUID, UUID]]:
    """Lock for update the open rounds the user is assigned to, and in the same ID order ``shared`` for sharing."""
    return await rounds_crud.lock_affected(db, user, shared=shared)


async def lock_open(db: AsyncSession, project: UUID, key: UUID) -> Summary:
    await rounds_crud.lock_round(db, project, key)
    row = (await read(db, project, '', key))[0]
    if row.phase == 'finalized':
        raise ContractFailureError('ROUND_FROZEN')
    return row


async def lock_for_request(db: AsyncSession, project: UUID, key: UUID, *, changes_round: bool) -> Summary:
    """Lock a round for a run request: shared to record it, and against other writers to add an attempt."""
    await rounds_crud.lock_round(db, project, key, read=not changes_round, key_share=changes_round)
    return (await read(db, project, '', key))[0]


async def update_round(
    db: AsyncSession,
    project: UUID,
    row: Summary,
    actor: UUID,
    now: datetime,
    *,
    cases: list[UUID] | None = None,
    team: list[UUID] | None = None,
) -> None:
    before = set(row.assignee_ids)
    after = set(team) if team is not None else before
    await rounds_crud.update_round(
        db, project, row.round_id, actor, now, cases=cases or [], added=after - before, removed=before - after
    )


async def participants(db: AsyncSession, user: UUID) -> list[tuple[UUID, UUID, UUID]]:
    return await rounds_crud.participants(db, user)
