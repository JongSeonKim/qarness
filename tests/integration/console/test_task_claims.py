"""Give accepted runs to the requester's PC against a real PC report and PostgreSQL."""

import asyncio
import json

from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest

from sqlalchemy import func, select, text, update

from backend.app.console.model.changes import Change
from backend.app.execution.model import dispatch as dispatch_model
from backend.app.execution.model import runs as run_model
from backend.app.execution.model.rounds import Round, RoundAssignee
from backend.app.user.model import AccountPermission, AccountProject
from backend.app.user.service import accounts, add_human
from tests.support.console_accounts import API
from tests.support.console_execution import (
    SUT,
    accept_runs,
    assignment_rows,
    build_world,
    claim_work,
    deny_permission,
    disable_account,
    disconnect_pc,
    job_rows,
    leave_project,
    link_account,
    queued_world,
    remove_from_project,
    replace_pc,
    run_signals,
    send_control,
    set_builtin,
)
from tests.support.console_execution import (
    app as app,
)
from tests.support.console_execution import (
    person as person,
)
from tests.support.console_execution import (
    project as project,
)
from tests.support.contract_tables import DISPATCH
from tests.support.daemon_owner import Owner
from tests.support.daemon_pairing import example_step
from tests.support.daemon_person import Person, login_expired, with_pc
from tests.support.project_locks import ordered_behind_row_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine
    from datetime import datetime

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration
type Factory = async_sessionmaker[AsyncSession]


async def test_lost_claim_answers_are_recovered_as_the_example_shows(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Put the example's specification in the queued job and compare both answers as written."""
    await queued_world(person, project)
    example = 'task-start-recovery.json'
    lost, restore = example_step(example, 'claim-lost'), example_step(example, 'claim-restore')
    spec = json.loads(
        json.dumps(lost['response']['body']['assignments'][0]['job_spec']).replace(
            '${account_ref}', str(person.owner_id)
        )
    )
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job))).one()
        job.spec = spec
        keys = {'T1': str(job.id), 'A1': str(job.run_id)}

    for step in (lost, restore):
        given = await claim_work(person, limit=step['request']['body']['limit'])

        expected = step['response']['body']['assignments'][0]
        assert given == [
            expected | {'task_id': keys['T1'], 'attempt_id': keys['A1'], 'job_spec': spec},
        ]

    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]


async def test_an_assignment_keeps_the_pc_and_the_accepted_profile(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Record the offer with what was true then, and send the queued specification without any credential."""
    world = await queued_world(person, project)
    # A later change of the profile does not reach what was accepted.
    async with isolated_db.begin() as db:
        await accounts.update_profile(
            db, person.owner_id, world.profiles['C'], provider='codex', model='mock-review', effort='high'
        )

    [given] = await claim_work(person)

    async with isolated_db() as db:
        job = (await db.scalars(select(run_model.Job))).one()
        offer = (await db.scalars(select(dispatch_model.Assignment))).one()
    assert (given['task_id'], given['attempt_id'], given['dispatch_gen']) == (str(job.id), str(job.run_id), 1)
    assert given['job_spec'] == job.spec
    assert (offer.device_id, offer.device_name, offer.generation, offer.os, offer.arch) == (
        'D2',
        '모의 · Desk 2',
        8,
        'macos',
        'arm64',
    )
    assert (offer.profile_id, offer.revision, offer.provider, offer.requested_model, offer.reasoning_effort) == (
        world.profiles['C'],
        1,
        'claude',
        'mock-exec',
        'low',
    )
    assert await job_rows(isolated_db) == [('assigned', None, 2)]
    assert await run_signals(isolated_db) == [(job.run_id, 1), (job.run_id, 2)]
    sent = json.dumps(given, ensure_ascii=False)
    session_cookie = person.headers['Cookie'].split('=', 1)[1]
    for secret in (person.token, session_cookie, 'member@example.org'):
        assert secret not in sent


async def test_what_the_pc_holds_is_not_sent_again(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Resend an unheld offer under its number before adding another."""
    await queued_world(person, project, 2)

    [first] = await claim_work(person)
    assert await claim_work(person) == [first]
    assert await claim_work(person, limit=0) == [first]
    assert await claim_work(person, limit=0, held=(first['task_id'],)) == []
    [second] = await claim_work(person, held=(first['task_id'],))

    assert second['task_id'] != first['task_id']
    assert [state for state, _, _ in await job_rows(isolated_db)] == ['assigned', 'assigned']
    assert len(await assignment_rows(isolated_db)) == 2


async def test_asking_for_no_work_assigns_nothing(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Leave the queue as it is for a claim of no new work."""
    await queued_world(person, project)

    assert await claim_work(person, limit=0) == []

    assert await job_rows(isolated_db) == [('queued', None, 1)]
    assert await assignment_rows(isolated_db) == []


def _isolation_not_ready(body: dict[str, Any]) -> None:
    body['isolation'] = {'mode': 'process', 'ready': False, 'reason': 'ledger_unavailable'}


def _model_gone(body: dict[str, Any]) -> None:
    for provider in body['providers']:
        provider['models'] = []


def _full(body: dict[str, Any]) -> None:
    body['capacity']['pc'] = {'used': 2, 'limit': 2}


@pytest.mark.parametrize(
    ('edit', 'reason'),
    [
        (login_expired('claude'), 'login'),
        (_isolation_not_ready, 'isolation_not_ready'),
        (_model_gone, 'model_unavailable'),
    ],
)
async def test_an_unready_pc_is_given_nothing_and_the_run_says_why(
    person: Person, project: UUID, isolated_db: Factory, edit: Callable[[dict[str, Any]], None], reason: str
) -> None:
    """Keep the frozen profile and wait until the PC can run it."""
    await queued_world(person, project)
    await person.report(edit)

    assert await claim_work(person) == []
    assert await claim_work(person) == []

    # One change of the screen is signalled once, however often the PC asks.
    assert await job_rows(isolated_db) == [('queued', reason, 2)]
    assert [version for _, version in await run_signals(isolated_db)] == [1, 2]
    async with isolated_db() as db:
        assert (await db.scalars(select(run_model.RunProfile.snapshot))).first() is not None
    await person.report()
    assert len(await claim_work(person)) == 1
    assert await job_rows(isolated_db) == [('assigned', None, 3)]


async def test_a_full_pc_is_told_about_slots_and_still_given_what_it_asks_for(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Leave the slot limit to the PC."""
    await queued_world(person, project)
    await person.report(_full)

    assert await claim_work(person, limit=0) == []
    assert await job_rows(isolated_db) == [('queued', 'slot', 2)]
    assert len(await claim_work(person)) == 1


@pytest.mark.parametrize('silence', [45, 90], ids=['unconfirmed', 'offline'])
async def test_a_pc_that_is_not_connected_is_given_nothing_and_no_reason_changes(
    person: Person, project: UUID, isolated_db: Factory, silence: int
) -> None:
    """The screens say the connection is lost when they are read, so it is not stored."""
    await queued_world(person, project)
    await person.report(login_expired('claude'))
    assert await claim_work(person) == []
    await person.report()
    person.clock[0] += timedelta(seconds=silence)

    assert await claim_work(person) == []

    assert await job_rows(isolated_db) == [('queued', 'login', 2)]
    assert await assignment_rows(isolated_db) == []
    await person.report()
    assert len(await claim_work(person)) == 1


async def test_the_person_limit_holds_and_lowering_it_keeps_what_was_given(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count every slot the person holds against the deployment setting."""
    await queued_world(person, project, 6)
    held: list[str] = []
    for _ in range(6):
        held += [given['task_id'] for given in await claim_work(person, held=tuple(held))]

    assert len(held) == 4
    assert [(state, reason) for state, reason, _ in await job_rows(isolated_db)][4:] == [('queued', 'person_limit')] * 2

    monkeypatch.setattr(app.state, 'person_tc_limit', 2)
    assert await claim_work(person, held=tuple(held)) == []
    assert [state for state, _, _ in await job_rows(isolated_db)].count('assigned') == 4
    assert sum(slot_held for *_, slot_held in await assignment_rows(isolated_db)) == 4


async def test_nothing_overtakes_a_waiting_exclusive_run(person: Person, project: UUID, isolated_db: Factory) -> None:
    """The second case of three runs alone, so the third waits behind it until it has run."""
    await queued_world(person, project, 3)
    async with isolated_db.begin() as db:
        await db.execute(
            update(run_model.Snapshot).where(run_model.Snapshot.title == 'Login 1').values(exclusive_run=True)
        )

    [first] = await claim_work(person)
    assert await claim_work(person, held=(first['task_id'],)) == []

    assert [(state, reason) for state, reason, _ in await job_rows(isolated_db)] == [
        ('assigned', None),
        ('queued', 'exclusive'),
        ('queued', 'exclusive'),
    ]


async def _ask_for_model(isolated_db: Factory, model: str) -> None:
    """Change the model the oldest queued run was accepted with."""
    async with isolated_db.begin() as db:
        job = (await db.scalars(select(run_model.Job).order_by(run_model.Job.queue_no).limit(1))).one()
        profile = await db.get_one(run_model.RunProfile, (job.run_id, 'tc'))
        assert profile.snapshot is not None
        profile.snapshot = profile.snapshot | {'requestedModel': model}


async def test_an_unready_exclusive_run_is_passed_over_until_it_can_run(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Keep the rest of the queue moving while the PC cannot run it, and hold it back again once it can."""
    await queued_world(person, project, 3)
    async with isolated_db.begin() as db:
        await db.execute(
            update(run_model.Snapshot).where(run_model.Snapshot.title == 'Login 0').values(exclusive_run=True)
        )
    await _ask_for_model(isolated_db, 'not-offered')

    [second] = await claim_work(person)
    assert [(state, reason) for state, reason, _ in await job_rows(isolated_db)] == [
        ('queued', 'model_unavailable'),
        ('assigned', None),
        ('queued', None),
    ]

    await _ask_for_model(isolated_db, 'mock-exec')
    assert await claim_work(person, held=(second['task_id'],)) == []
    assert [(state, reason) for state, reason, _ in await job_rows(isolated_db)] == [
        ('queued', 'exclusive'),
        ('assigned', None),
        ('queued', 'exclusive'),
    ]


async def test_a_review_goes_first_and_then_the_roles_take_turns(
    app: FastAPI, person: Person, project: UUID, isolated_db: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing queues reviews yet, so rows stand in for them beside the accepted runs."""
    monkeypatch.setattr(app.state, 'review_dispatch_enabled', True)
    await queued_world(person, project, 2)
    async with isolated_db.begin() as db:
        jobs = list(await db.scalars(select(run_model.Job).order_by(run_model.Job.queue_no)))
        await db.execute(
            update(run_model.RunProfile)
            .where(run_model.RunProfile.role == 'review')
            .values(
                snapshot={
                    'profileId': str(uuid4()),
                    'revision': 1,
                    'provider': 'codex',
                    'requestedModel': 'mock-review',
                    'reasoningEffort': 'high',
                }
            )
        )
        for number, job in enumerate(jobs, 3):
            db.add(
                run_model.Job(
                    id=uuid4(),
                    run_id=job.run_id,
                    owner_id=job.owner_id,
                    role='review',
                    spec=job.spec
                    | {
                        'role': 'review',
                        'source_attempt': {'task_id': str(job.id), 'attempt_id': str(job.run_id), 'dispatch_gen': 1},
                    }
                    | {'evidence_refs': ['E1']},
                    spec_fingerprint='0' * 64,
                    queue_no=number,
                    queued_at=job.queued_at,
                    state='queued',
                )
            )

    held: list[str] = []
    roles: list[str] = []
    for _ in range(4):
        [given] = await claim_work(person, held=tuple(held))
        held.append(given['task_id'])
        roles.append(given['job_spec']['role'])

    assert roles == ['review', 'exec', 'review', 'exec']


async def test_a_round_that_needs_a_test_account_is_left_out(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Give out no work of a round whose target has a test account."""
    world = await queued_world(person, project)
    await link_account(isolated_db, world)

    assert await claim_work(person) == []

    assert await assignment_rows(isolated_db) == []


async def test_a_person_who_lost_the_permission_is_given_nothing(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Judge the requester again at the time of the claim."""
    await queued_world(person, project)
    async with isolated_db.begin() as db:
        db.add(AccountPermission(account_id=person.owner_id, code='console.qa.write', effect='deny'))

    assert await claim_work(person) == []

    assert await assignment_rows(isolated_db) == []


async def test_another_persons_pc_is_given_nothing(person: Person, project: UUID, isolated_db: Factory) -> None:
    """Offer work only to the requester's own PC."""
    await queued_world(person, project)
    async with isolated_db.begin() as db:
        other = await add_human(db, email='other@example.org', hashed_password='fixture', role='user')
        db.add(AccountProject(account_id=other, project_id=project))
        await set_builtin(db, other, 'tc_default', 'A')
    theirs = await with_pc(person.client, isolated_db, other, person.clock, token='other-device-token')
    await theirs.connect()

    assert await claim_work(theirs) == []
    assert len(await claim_work(person)) == 1
    assert await claim_work(theirs, limit=0) == []


async def test_claims_sent_at_once_and_after_reconnecting_give_one_slot(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Hold one slot however often the same offer is asked for."""
    await queued_world(person, project, 3)
    repeated = str(uuid4())

    async with asyncio.timeout(30):
        answers = await asyncio.gather(
            *(claim_work(person) for _ in range(4)), *(claim_work(person, request_id=repeated) for _ in range(4))
        )
    for _ in range(3):
        await person.connect()
        answers.append(await claim_work(person))

    assert len({given['task_id'] for answer in answers for given in answer}) == 1
    assert all(len(answer) == 1 for answer in answers)
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', True, True)]


@pytest.mark.parametrize('claim_first', [True, False], ids=['claim-first', 'change-first'])
@pytest.mark.parametrize(
    'prepare',
    [replace_pc, disconnect_pc, remove_from_project, disable_account],
    ids=lambda call: call.__name__.strip('_'),
)
async def test_a_claim_and_a_loss_of_access_take_turns(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    prepare: Callable[[Person, UUID, UUID], Coroutine[Any, Any, Callable[[], Coroutine[Any, Any, Any]]]],
    *,
    claim_first: bool,
) -> None:
    """Whichever commits first, nothing is given after the loss."""
    await queued_world(person, project)
    change = await prepare(person, project, administrator)

    async def claim() -> dict[str, Any]:
        return await send_control(person, 'tasks.claim', {'limit': 1, 'held_task_ids': [], 'held': []})

    if claim_first:
        answer, _ = await ordered_behind_row_lock(isolated_db, 'account', person.owner_id, claim, change)
    else:
        _, answer = await ordered_behind_row_lock(isolated_db, 'account', person.owner_id, change, claim)

    given = answer['body']['assignments'] if answer['ok'] else []
    assert len(given) == claim_first
    # A lost project is noticed at the next claim; the other changes withdraw the offer in their own commit.
    returned = prepare is not remove_from_project
    assert await assignment_rows(isolated_db) == ([(1, 8, 'D2', not returned, not returned)] if claim_first else [])
    if claim_first:
        assert [state for state, _, _ in await job_rows(isolated_db)] == ['queued' if returned else 'assigned']


async def test_a_new_pc_is_given_the_unstarted_work_under_the_next_number(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Free the old slot at replacement and offer the unchanged work to the new PC."""
    await queued_world(person, project)
    [first] = await claim_work(person)
    old_token = person.token
    owner = Owner(person.client, person.sessions, person.owner_id, person.clock)
    owner.headers = person.headers

    pc = await owner.connect('D3', 'replace')

    # Returned to the queue and told of the lost connection in one commit, with one signal of the latest version.
    assert await job_rows(isolated_db) == [('queued', None, 4)]
    assert [version for _, version in await run_signals(isolated_db)] == [1, 2, 4]
    assert (await send_control(person, 'tasks.claim', {'limit': 0, 'held_task_ids': [], 'held': []}))['error'][
        'code'
    ] == ('stale_epoch')
    person.token, person.device_id, person.generation = pc.token, pc.device_id, pc.epoch
    assert person.token != old_token
    await person.connect()
    [second] = await claim_work(person)

    assert second == first | {'dispatch_gen': 2}
    async with isolated_db() as db:
        held = await db.scalar(
            select(func.count())
            .select_from(dispatch_model.Occupancy)
            .where(dispatch_model.Occupancy.released_at.is_(None))
        )
    assert held == 1
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False), (2, 9, 'D3', True, True)]


_LOSSES = {'qa_permission': deny_permission, 'project_access': leave_project}


@pytest.mark.parametrize('limit', [1, 0])
@pytest.mark.parametrize(('held', 'lost', 'outcome'), DISPATCH['redelivery'])
async def test_redelivery(
    person: Person,
    project: UUID,
    isolated_db: Factory,
    lost: list[str],
    outcome: str,
    limit: int,
    *,
    held: bool,
) -> None:
    """Send the specification again only to someone who may still see it, and otherwise withdraw the offer."""
    await queued_world(person, project)
    [first] = await claim_work(person)
    for loss in lost:
        await _LOSSES[loss](person)

    again = await claim_work(person, limit=limit, held=(first['task_id'],) if held else ())

    returned = outcome == 'return_to_queue'
    assert again == ([first] if outcome == 'same_assignment' else [])
    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', not returned, not returned)]
    assert await job_rows(isolated_db) == [('queued', None, 3) if returned else ('assigned', None, 2)]
    assert [version for _, version in await run_signals(isolated_db)] == ([1, 2, 3] if returned else [1, 2])


async def _deny_and_claim(  # ruff:ignore[unused-async]
    person: Person, _project: UUID, _administrator: UUID
) -> Callable[[], Coroutine[Any, Any, Any]]:
    async def change() -> None:
        await deny_permission(person)
        assert await claim_work(person) == []

    return change


_ENDS = {
    'redelivery_denied': _deny_and_claim,
    'disconnect': disconnect_pc,
    'account_disabled': disable_account,
    'replacement': replace_pc,
}


async def _queued_as(isolated_db: Factory) -> tuple[int, datetime, dict[str, object]]:
    """What fixes a job's place in the queue and what it runs."""
    async with isolated_db() as db:
        job = (await db.scalars(select(run_model.Job))).one()
        return job.queue_no, job.queued_at, job.spec


@pytest.mark.parametrize(('event', 'run_ended', 'effects'), DISPATCH['return_to_queue'])
async def test_return_to_queue(
    person: Person,
    project: UUID,
    administrator: UUID,
    isolated_db: Factory,
    event: str,
    effects: list[str],
    *,
    run_ended: bool,
) -> None:
    """Close what was never allowed to start, and queue it again unless its run is already over."""
    await queued_world(person, project)
    queued = await _queued_as(isolated_db)
    await claim_work(person)
    change = await _ENDS[event](person, project, administrator)
    if run_ended:
        async with isolated_db.begin() as db:
            await db.execute(update(run_model.Run).values(status='aborted', ended_at=person.clock[0]))

    await change()

    again = 'queue_in_original_order' in effects
    assert await assignment_rows(isolated_db) == [
        (1, 8, 'D2', 'close_assignment' not in effects, 'release_occupancy' not in effects)
    ]
    # Ending a registration also changes the connection, which raises the returned run once more in the same commit.
    latest = 3 if event == 'redelivery_denied' else 4
    assert await job_rows(isolated_db) == [('queued', None, latest) if again else ('assigned', None, 2)]
    assert [version for _, version in await run_signals(isolated_db)] == ([1, 2, latest] if again else [1, 2])
    assert await _queued_as(isolated_db) == queued


async def test_returned_work_waits_for_access_and_keeps_its_place(
    person: Person, project: UUID, isolated_db: Factory
) -> None:
    """Leave the run waiting while its requester cannot see the project, and offer it first once they can."""
    await queued_world(person, project, 2)
    [first] = await claim_work(person)
    await leave_project(person)
    assert await claim_work(person) == []
    assert await claim_work(person) == []

    async with isolated_db.begin() as db:
        db.add(AccountProject(account_id=person.owner_id, project_id=project))
    [again] = await claim_work(person)

    assert again == first | {'dispatch_gen': 2}


async def test_disabling_locks_the_rounds_it_replaces_and_returns_in_one_pass(
    person: Person, project: UUID, administrator: UUID, isolated_db: Factory
) -> None:
    """Taken in two passes, the round to return could be waited for while a higher one is already held."""
    world = await build_world(person, project)
    created = await person.client.post(
        f'{API}/projects/{project}/rounds',
        headers=person.headers | {'Idempotency-Key': 'second'},
        json={
            'sutVersion': 'v1',
            'sutUrls': SUT,
            'tcIds': [str(world.cases[0])],
            'profiles': {role: str(world.profiles[letter]) for role, letter in world.chosen.items()},
        },
    )
    assert created.status_code == 201, created.text
    low, high = sorted([UUID(world.round_id), UUID(created.json()['roundId'])])
    world.round_id = str(low)
    await accept_runs(world)
    await claim_work(person)
    # The lower round only holds the offer; the higher one also needs another assignee.
    async with isolated_db.begin() as db:
        await db.execute(update(RoundAssignee).where(RoundAssignee.round_id == low).values(user_id=administrator))
    disable = await disable_account(person, project, administrator)
    blocked = text('SELECT exists(SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))')

    async with asyncio.timeout(20):
        async with isolated_db.begin() as holder:
            await holder.execute(select(Round.id).where(Round.id == low).with_for_update())
            pid = await holder.scalar(text('SELECT pg_backend_pid()'))
            disabling = asyncio.ensure_future(disable())
            async with isolated_db() as watch:
                while not await watch.scalar(blocked, {'pid': pid}):
                    assert not disabling.done()
                    await asyncio.sleep(0.01)
                    await watch.rollback()
            async with isolated_db.begin() as other:
                await other.execute(select(Round.id).where(Round.id == high).with_for_update(nowait=True))
        await disabling

    assert await assignment_rows(isolated_db) == [(1, 8, 'D2', False, False)]
    async with isolated_db() as db:
        assignees = await db.execute(select(RoundAssignee.round_id, RoundAssignee.user_id))
        assert sorted(assignees.all()) == [(low, administrator), (high, administrator)]
        signals = list(await db.scalars(select(Change.type).where(Change.scope == 'project').order_by(Change.seq)))
    # One run returned to the queue and one round given another assignee.
    assert sorted(signals[-2:]) == ['round.changed', 'run.changed']
