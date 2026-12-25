"""Accept a batch of TC runs into the requester's queue.

The request is first recorded with every item pending and the one profile per role that all of them run with, after
checking that these are the profiles the person saw. Each item is then accepted or refused in its own transaction, so a
failure part way leaves the rest pending for a resend of the same request. Rows are locked in the order account, daemon
owner, round, round case, run, catalog; the stream head is last.
"""

from collections.abc import Mapping  # ruff:ignore[typing-only-standard-library-import]
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import environment as judgement
from backend.app.console.schema.rounds import (
    Batch,
    BatchItem,
    BatchResult,
    BatchResultItem,
    StoredBatch,
)
from backend.app.console.schema.runs import ProfileSnapshot, RunProfiles
from backend.app.console.service import environment, inbox, project_access, task_wake
from backend.app.execution.service import rounds, runs
from backend.app.system.service import replay
from backend.app.user.service import accounts, sessions
from backend.app.user.service import daemon as user_daemon
from backend.common.exception.contract_failure import ContractFailureError
from backend.common.log import log
from backend.common.response.contract_error import ContractError
from backend.database.db import SessionFactory, request_transaction

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession

_ROLES: tuple[runs.Role, ...] = ('tc', 'review')
_BUILTIN_KINDS: Mapping[runs.Role, Literal['tc_default', 'review_default']] = {
    'tc': 'tc_default',
    'review': 'review_default',
}


@dataclass(frozen=True, slots=True)
class _Recorded:
    request: replay.Request
    stored: StoredBatch
    items: list[replay.Item]


def _result_item(item: replay.Item) -> BatchResultItem:
    return BatchResultItem.model_validate({'tcId': item.tc_id, 'itemKey': item.item_key, **item.result})


async def restore(db: AsyncSession, request: replay.Request) -> BatchResult:
    """The batch as far as it got. The caller has checked who asks."""
    return BatchResult(items=[_result_item(item) for item in await replay.read_items(db, request)])


async def submit(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    round_id: UUID,
    body: Batch,
    key: str,
    *,
    operation: str,
    wake: task_wake.Wake,
) -> BatchResult:
    """Record the request, then settle every pending item. A resend settles only what is still pending.

    An item whose own transaction fails on a server fault stays pending, and the others are still settled.
    """
    recorded = await _record(factory, identity, round_id, body, key, operation=operation)
    sent = {item.item_key: item for item in body.items}
    items: list[replay.Item] = []
    for item in recorded.items:
        if item.result['state'] != 'pending':
            items.append(item)
            continue
        try:
            items.append(await _settle(factory, identity, round_id, recorded, item, sent[item.item_key], wake=wake))
        except ContractFailureError:
            # The requester lost the session or the access; that answers the whole request.
            raise
        except Exception as exc:
            log.warning('A run request item is left pending: {} {}', item.item_id, type(exc).__name__)
            items.append(item)
    return BatchResult(items=[_result_item(item) for item in items])


async def _requester(db: AsyncSession, identity: sessions.SessionIdentity) -> sessions.Principal:
    await accounts.lock_accounts(db, [identity.account_id])
    actor = await sessions.recheck_session(db, identity, lock=False)
    await project_access.require_qa(db, actor, write=True)
    return actor


async def _project(db: AsyncSession, actor: sessions.Principal, round_id: UUID) -> UUID:
    project_id = await rounds.project_for_replay(db, round_id, await sessions.project_scope(db, actor))
    await project_access.project_for(db, actor, project_id)
    return project_id


async def _record(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    round_id: UUID,
    body: Batch,
    key: str,
    *,
    operation: str,
) -> _Recorded:
    owner = identity.account_id
    async with request_transaction(factory) as db:
        actor = await _requester(db, identity)
        digest = await replay.round_key(db, key)
        request = replay.round_request(
            owner, operation, digest, body.model_dump(mode='json', by_alias=True, exclude_unset=True)
        )
        if previous := await replay.find_round(db, owner, digest):
            await project_access.project_for(
                db,
                actor,
                await rounds.project_for_replay(db, previous.round_id, await sessions.project_scope(db, actor)),
            )
            if previous.request != request:
                raise ContractFailureError('REQUEST_CHANGED')
            return _Recorded(request, StoredBatch.model_validate(previous.result), await replay.read_items(db, request))

        await user_daemon.lock_view(db, owner)
        project_id = await _project(db, actor, round_id)
        row = await rounds.lock_for_request(db, project_id, round_id, changes_round=False)
        if row.phase == 'finalized':
            raise ContractFailureError('ROUND_FROZEN')
        if not {item.tc_id for item in body.items} <= await rounds.case_ids(db, project_id, round_id):
            raise ContractFailureError('NOT_FOUND')
        if await replay.item_keys_used(db, request, [item.item_key for item in body.items]):
            raise ContractFailureError('REQUEST_CHANGED')

        facts = await user_daemon.read_environment_facts(db, owner, now=user_daemon.now_utc())
        own = await rounds.profile_choices(db, round_id, owner)
        stored = StoredBatch(generation=_generation(facts), profiles=_profiles(body, own, facts.profiles))
        replay.save(db, request, round_id=round_id, result=stored.model_dump(mode='json', by_alias=True))
        items = [
            replay.NewItem(
                uuid4(), item.item_key, item.tc_id, item.model_dump(mode='json', by_alias=True, exclude_unset=True)
            )
            for item in body.items
        ]
        await replay.record_items(db, request, items)
        return _Recorded(request, stored, await replay.read_items(db, request))


def _generation(facts: user_daemon.EnvironmentFacts) -> int | None:
    """The generation of the registration that is in force, if any."""
    if facts.device is None or facts.device.connection == 'disconnected':
        return None
    return facts.history[0].generation


def _profiles(batch: Batch, own: dict[str, UUID], profiles: tuple[user_daemon.ProfileRecord, ...]) -> RunProfiles:
    """The profile each role runs with: the person's choice for the round, else the built-in one.

    The whole request is refused when these are not what the person saw. A review that was not compared is left empty
    when its chosen profile was removed, so that a choice the confirmation does not show cannot block the run.
    """
    live = {profile.profile_id: profile for profile in profiles}
    builtins = {profile.kind: profile for profile in profiles if profile.kind != 'custom'}
    chosen: dict[runs.Role, ProfileSnapshot | None] = {}
    removed: set[runs.Role] = set()
    for role in _ROLES:
        profile = live.get(own[role]) if role in own else builtins[_BUILTIN_KINDS[role]]
        if profile is None:
            removed.add(role)
        chosen[role] = _snapshot(profile) if profile else None

    expected = batch.expected_profiles
    seen = {
        role: (ref.profile_id, ref.revision) if (ref := getattr(expected, role)) else None
        for role in _ROLES
        if role in expected.model_fields_set
    }
    used = {role: (copy.profile_id, copy.revision) if copy else None for role, copy in chosen.items()}
    if code := judgement.profile_refusal(used, removed, seen):
        raise ContractFailureError(code)
    tc = chosen['tc']
    assert tc is not None  # An unset or removed execution profile is refused above.
    return RunProfiles(tc=tc, review=chosen['review'])


def _snapshot(profile: user_daemon.ProfileRecord) -> ProfileSnapshot | None:
    """The copy to keep, or nothing while a built-in profile has no model."""
    if profile.provider is None or profile.model is None:
        return None
    return ProfileSnapshot(
        profile_id=profile.profile_id,
        kind=profile.kind,
        revision=profile.revision,
        name=profile.name,
        provider=cast('judgement.WebProvider', profile.provider),
        requested_model=profile.model,
        reasoning_effort=cast('judgement.Effort | None', profile.effort),
    )


async def _settle(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    round_id: UUID,
    recorded: _Recorded,
    item: replay.Item,
    sent: BatchItem,
    *,
    wake: task_wake.Wake,
) -> replay.Item:
    owner = identity.account_id
    async with request_transaction(factory) as db:
        actor = await _requester(db, identity)
        await user_daemon.lock_view(db, owner)
        project_id = await _project(db, actor, round_id)
        row = await rounds.lock_for_request(db, project_id, round_id, changes_round=True)
        # Another resend of the same request may have settled the item while this one waited for the locks.
        current = await replay.read_item(db, item.item_id)
        if current.result['state'] != 'pending':
            return current
        now = user_daemon.now_utc()
        accepted = await _accept(db, owner, project_id, row, recorded, current, sent, now=now)
        if isinstance(accepted, str):
            await replay.finish_item(db, item.item_id, _refusal(accepted))
        else:
            await rounds.update_round(db, project_id, row, owner, now)
            await replay.finish_item(db, item.item_id, accepted.result)
            told: set[UUID] = set()
            if (replaced := accepted.replaced) is not None and replaced.status == 'aborted':
                told = await inbox.resolve_failure(
                    db, project_id, requester_id=replaced.requester_id, run_id=replaced.run_id, now=now
                )
            await changes_crud.record_run_added(
                db, project_id, round_id, row.version + 1, accepted.run_id, now, requester_id=owner, inbox=told
            )
        settled = await replay.read_item(db, item.item_id)
        woken = await task_wake.targets(db)
    wake(woken)
    return settled


def _refusal(code: str) -> dict[str, object]:
    error = ContractError(code=code, reason=code.replace('_', ' ').capitalize(), retryable=False)
    return {'state': 'rejected', 'error': error.model_dump()}


@dataclass(frozen=True, slots=True)
class _Accepted:
    run_id: UUID
    result: dict[str, object]
    # The latest attempt the new one comes after, if the case was run before.
    replaced: runs.Latest | None


async def _accept(
    db: AsyncSession,
    owner: UUID,
    project_id: UUID,
    row: rounds.Summary,
    recorded: _Recorded,
    item: replay.Item,
    sent: BatchItem,
    *,
    now: datetime,
) -> _Accepted | str:
    """Queue the run, or return the code that refuses the item without having written anything."""
    if row.phase == 'finalized':
        return 'ROUND_FROZEN'
    if row.account_targets:
        return 'SUT_ACCOUNT_UNSUPPORTED'
    case_id = await runs.lock_case(db, project_id, row.round_id, item.tc_id)
    assert case_id is not None  # A recorded item names a case of this round, and cases are not removed.
    latest = await runs.lock_latest(db, case_id)
    attempt_no = runs.next_attempt(latest, sent.expected_attempt_no)
    if attempt_no is None:
        return 'ATTEMPT_CHANGED'
    facts = await user_daemon.read_environment_facts(db, owner, now=now)
    generation = _generation(facts)
    if generation is None:
        return 'NOT_CONNECTED'
    if generation != recorded.stored.generation:
        return 'STALE_GENERATION'
    surroundings = environment.surroundings_of(facts, now=now)
    requested, review = recorded.stored.profiles.tc, recorded.stored.profiles.review
    saved = judgement.SavedChoice(requested.provider, requested.requested_model, requested.reasoning_effort)
    if code := judgement.refusal_code(judgement.tc_execution(surroundings, saved)):
        return code

    profiles = RunProfiles(
        tc=_with_effort(requested, surroundings, 'tc'),
        review=_with_effort(review, surroundings, 'review') if review else None,
    )
    stored = profiles.model_dump(mode='json', by_alias=True)
    effort = profiles.tc.reasoning_effort
    assert effort is not None  # A model without a default effort is refused above.
    run_id = await runs.queue(
        db,
        runs.NewRun(
            project_id=project_id,
            case_id=case_id,
            tc_id=item.tc_id,
            attempt_no=attempt_no,
            requester=owner,
            sut_targets=row.sut_urls,
            sut_version=row.sut_version,
            agent=runs.Agent(
                provider=judgement.WEB_PROVIDERS[profiles.tc.provider],
                model=profiles.tc.requested_model,
                effort=effort,
                profile_id=str(profiles.tc.profile_id),
                revision=profiles.tc.revision,
            ),
            tc_profile=stored['tc'],
            review_profile=stored['review'],
        ),
        now=now,
    )
    result = {'state': 'accepted', 'runId': str(run_id), 'attemptNo': attempt_no, 'profiles': stored}
    return _Accepted(run_id, result, latest)


def _with_effort(
    profile: ProfileSnapshot, surroundings: judgement.Surroundings, role: Literal['tc', 'review']
) -> ProfileSnapshot:
    """Replace the model's own default with the effort the PC reports for it now.

    A review of a model the PC does not offer keeps none until it is first assigned.
    """
    if profile.reasoning_effort is not None:
        return profile
    reported = judgement.default_effort(surroundings.providers[profile.provider], profile.requested_model, role)
    return profile.model_copy(update={'reasoning_effort': reported})
