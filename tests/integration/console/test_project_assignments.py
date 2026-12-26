from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from sqlalchemy import func, select

from backend.app.catalog.service import projects
from backend.app.console.model.changes import Change
from backend.app.system.model import Audit
from backend.app.user.model import AccountProject
from backend.app.user.service import add_human
from tests.support.catalog_contract import CASES
from tests.support.console_accounts import API, assert_contract_error, client_for_console, issue_session_headers
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def _projects(isolated_db: async_sessionmaker[AsyncSession]) -> dict[str, UUID]:
    """The contract's three active projects and one that does not exist."""
    async with isolated_db.begin() as db:
        ids = {name: (await projects.create_project(db, key=name.upper() * 2, name=name)).id for name in 'abc'}
    return ids | {'x': uuid4()}


async def _member(isolated_db: async_sessionmaker[AsyncSession], assigned: list[UUID], role: str = 'user') -> UUID:
    async with isolated_db.begin() as db:
        member = await add_human(db, email='assigned@example.org', hashed_password='fixture', role=role)
        db.add_all(AccountProject(account_id=member, project_id=project) for project in assigned)
    return member


async def _assigned(isolated_db: async_sessionmaker[AsyncSession], member: UUID) -> set[UUID]:
    async with isolated_db() as db:
        return set(await db.scalars(select(AccountProject.project_id).where(AccountProject.account_id == member)))


async def _count(isolated_db: async_sessionmaker[AsyncSession], event: str) -> int:
    async with isolated_db() as db:
        return await db.scalar(select(func.count()).select_from(Audit).where(Audit.event == event)) or 0


@pytest.mark.parametrize(('current', 'seen', 'sent', 'status', 'code', 'saved', 'audits'), CASES['catalog_assignments'])
async def test_assignments_are_compared_with_the_list_the_administrator_saw(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    current: list[str],
    seen: list[str],
    sent: list[str],
    status: int,
    code: str | None,
    saved: list[str],
    audits: int,
) -> None:
    """Save only over the list that was seen, and record and signal nothing unless it changes."""
    ids = await _projects(isolated_db)
    member = await _member(isolated_db, [ids[name] for name in current])
    admin = await issue_session_headers(isolated_db, administrator)
    body = {'expectedProjectIds': [str(ids[name]) for name in seen], 'projectIds': [str(ids[name]) for name in sent]}
    async with client_for_console() as client:
        response = await client.put(f'{API}/users/{member}/projects', headers=admin, json=body)
    if code:
        assert_contract_error(response, status, code)
    else:
        assert response.status_code == status
    assert await _assigned(isolated_db, member) == {ids[name] for name in saved}
    assert await _count(isolated_db, 'project_access_changed') == audits
    async with isolated_db() as db:
        assert bool(await db.scalar(select(func.count()).select_from(Change))) == bool(audits)


async def test_only_one_of_two_administrators_saving_together_is_applied(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """The save that waited for the account finds the other administrator's change and leaves it alone."""
    ids = await _projects(isolated_db)
    member = await _member(isolated_db, [ids['a']])
    async with isolated_db.begin() as db:
        second = await add_human(db, email='second@example.org', hashed_password='fixture', role='admin')
    first_headers, second_headers = [await issue_session_headers(isolated_db, who) for who in (administrator, second)]
    async with client_for_console() as client:

        async def save(headers: dict[str, str], added: str) -> httpx.Response:
            body = {'expectedProjectIds': [str(ids['a'])], 'projectIds': [str(ids['a']), str(ids[added])]}
            return await client.put(f'{API}/users/{member}/projects', headers=headers, json=body)

        applied, refused = await ordered_behind_row_lock(
            isolated_db, 'account', member, lambda: save(first_headers, 'b'), lambda: save(second_headers, 'c')
        )
    assert applied.status_code == 204
    assert_contract_error(refused, 409, 'STALE_REVISION')
    assert await _assigned(isolated_db, member) == {ids['a'], ids['b']}
    assert await _count(isolated_db, 'project_access_changed') == 1


@pytest.mark.parametrize(('_seen', 'current', 'sent', 'status', 'saved', 'audits'), CASES['catalog_role_races'])
async def test_a_role_changed_since_it_was_seen_is_already_the_one_sent(
    administrator: UUID,
    isolated_db: async_sessionmaker[AsyncSession],
    _seen: str,
    current: str,
    sent: str,
    status: int,
    saved: str,
    audits: int,
) -> None:
    """Answer 204 without another audit when another administrator already saved the same role."""
    member = await _member(isolated_db, [], role=current)
    admin = await issue_session_headers(isolated_db, administrator)
    async with client_for_console() as client:
        response = await client.put(f'{API}/users/{member}/role', headers=admin, json={'role': sent})
        assert response.status_code == status
        people = (await client.get(f'{API}/permissions', headers=admin)).json()
    assert {person['id']: person['role'] for person in people}[str(member)] == saved
    assert await _count(isolated_db, 'role_changed') == audits
