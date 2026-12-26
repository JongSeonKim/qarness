from datetime import UTC, datetime
from typing import TYPE_CHECKING

from backend.app.catalog.service import categories, projects, test_cases
from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import environment as judgement
from backend.app.console.domain import stream as stream_rules
from backend.app.console.schema.catalog import CategoryRef
from backend.app.console.schema.rounds import (
    AddCases,
    Assignee,
    CasesAdded,
    ChooseProfile,
    ChosenProfile,
    ExecutionView,
    MyProfiles,
    ProfileChoices,
    ReplaceAssignees,
    RequestResult,
    RoundAssignees,
    RoundCreate,
    RoundCreated,
    RoundOption,
    RoundOptions,
    RoundQuery,
    RoundSummary,
    RoundView,
    RoundViewCase,
    StoredCreation,
    StoredTeam,
    WaitingCancelled,
)
from backend.app.console.schema.runs import Cleanup, StopView
from backend.app.console.service import inbox, project_access, run_requests, run_view, stream
from backend.app.execution.service import rounds, runs
from backend.app.system.service import audit, replay
from backend.app.user.service import accounts, daemon_control, sessions
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings
from backend.database.db import SessionFactory, request_transaction

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


# How many rounds the home screen chooses: the newest of all and the newest still open.
_RECENT_ROUNDS = 3
_OPEN_ROUNDS = 2


async def _require_choosable(db: AsyncSession, owner: UUID, profile_id: UUID) -> None:
    """The caller holds the owner's account lock, which every profile write takes first."""
    profile = await accounts.find_profile(db, owner, profile_id)
    if not judgement.choosable(profile.kind if profile else None):
        raise ContractFailureError('PROFILE_UNAVAILABLE')


def _my_profiles(chosen: dict[str, UUID]) -> MyProfiles:
    return MyProfiles(tc=chosen.get('tc'), review=chosen.get('review'))


def _team(emails: dict[UUID, str], ids: list[UUID]) -> list[Assignee]:
    return [Assignee(user_id=user, email=emails[user]) for user in ids]


async def options(db: AsyncSession, actor: sessions.Principal, project_id: UUID) -> RoundOptions:
    writable = await project_access.require_qa(db, actor)
    project = await project_access.project_for(db, actor, project_id)
    candidates = await accounts.eligible_readers(db, project_id)
    targets = await projects.list_targets(db, project_id)
    labels = await test_cases.case_labels(db, project_id)
    selected = await test_cases.head_category_ids(db, project_id)
    return RoundOptions(
        can_write_rounds=writable,
        account_targets=[t.name for t in targets if t.test_account_version],
        defaults_revision=project.sut_targets_version,
        sut_urls={t.name: t.url for t in targets} or None,
        assignee_candidates=_team(candidates, list(candidates)),
        cases=[
            RoundOption(tc_id=tc, tc_key=key, name=name, category_ids=selected.get(tc, [])) for tc, key, name in labels
        ],
        categories=[
            CategoryRef(id=item.id, name=item.name) for item in await categories.list_categories(db, project_id)
        ],
    )


def _round_view(
    row: rounds.Summary, emails: dict[UUID, str], counted: tuple[runs.RoundPhase, RoundSummary]
) -> RoundView:
    phase, summary = counted
    return RoundView(
        round_id=row.round_id,
        round_no=row.round_no,
        name=row.name,
        sut_version=row.sut_version,
        sut_urls=row.sut_urls,
        created_by_email=emails[row.created_by],
        assignees=_team(emails, row.assignee_ids),
        assignee_version=row.assignee_version,
        tc_count=row.tc_count,
        created_at=row.created_at,
        last_activity_at=row.last_activity_at,
        phase=phase,
        version=row.version,
        summary=summary,
    )


async def _home(db: AsyncSession, actor: sessions.Principal, project_id: UUID, *, writable: bool) -> ExecutionView:
    """The fixed home screen: the inbox, the newest rounds and the newest rounds still open.

    The two sets of rounds are chosen apart, so that old open rounds are not hidden behind ended ones.
    """
    now = daemon_control.now_utc()
    recent = await rounds.recent_ids(db, project_id, _RECENT_ROUNDS)
    unfinished, open_count = await rounds.in_progress_ids(db, project_id, _OPEN_ROUNDS)
    rows = await rounds.read(db, project_id, '', None, ids={*recent, *unfinished})
    counted = await run_view.summaries(db, {row.round_id: row.phase == 'finalized' for row in rows}, now=now)
    emails = await accounts.account_emails(db, [user for row in rows for user in [row.created_by, *row.assignee_ids]])
    received = await inbox.summary(db, actor.account.id, project_id)
    position = await stream.position(db, actor.account.id, project_id)
    return ExecutionView(
        can_write_rounds=writable,
        screen='S3',
        cursor=stream_rules.encode(position),
        project_seq=position.project_seq,
        self_seq=position.self_seq,
        rounds=[_round_view(row, emails, counted[row.round_id]) for row in rows],
        as_of=now,
        inbox=received,
        open_round_count=open_count,
    )


async def view(db: AsyncSession, actor: sessions.Principal, project_id: UUID, query: RoundQuery) -> ExecutionView:
    writable = await project_access.require_qa(db, actor)
    await project_access.project_for(db, actor, project_id)
    if query.screen == 'S3':
        return await _home(db, actor, project_id, writable=writable)
    rows = await rounds.read(db, project_id, query.search or '', query.round_id, round_no=query.round_no)
    # The one round a detail screen reads, however the query named it.
    round_id = None if query.screen == 'S4' else rows[0].round_id
    # One moment for the whole response, so that the counts and the attempts read every PC the same way.
    now = daemon_control.now_utc()
    counted = await run_view.summaries(db, {row.round_id: row.phase == 'finalized' for row in rows}, now=now)
    if query.filter:
        rows = [row for row in rows if counted[row.round_id][0] == query.filter]
    found = await runs.round_attempts(db, round_id) if round_id else {}
    # Refused before anything about the run is read: it has to be an attempt of this round.
    if query.run_id and not any(item.run_id == query.run_id for items in found.values() for item in items):
        raise ContractFailureError('NOT_FOUND')
    requesters = [item.requester_id for items in found.values() for item in items]
    emails = await accounts.account_emails(
        db, requesters + [user for row in rows for user in [row.created_by, *row.assignee_ids]]
    )
    items = [_round_view(row, emails, counted[row.round_id]) for row in rows]
    detail = None
    if round_id:
        reason = await audit.replacement(db, project_id, round_id, items[0].assignee_version)
        if reason in ('access_lost', 'account_disabled'):
            items[0].assignee_replacement = reason
        ids = await rounds.case_ids(db, project_id, round_id)
        attempts, detail = await run_view.read(db, found, emails, query.run_id, can_write=writable, now=now)
        items[0].cases = [
            RoundViewCase(tc_id=tc, tc_key=key, name=name, attempts=attempts.get(tc, []))
            for tc, key, name in await test_cases.case_labels(db, project_id, ids)
        ]
        items[0].my_profiles = _my_profiles(await rounds.profile_choices(db, round_id, actor.account.id))
        items[0].account_targets = rows[0].account_targets
    position = await stream.position(db, actor.account.id, project_id)
    shown = ExecutionView(
        can_write_rounds=writable,
        screen=query.screen,
        cursor=stream_rules.encode(position),
        project_seq=position.project_seq,
        self_seq=position.self_seq,
        rounds=items,
    )
    if detail is not None:
        shown.detail = detail
    return shown


def _created(round_id: UUID, result: StoredCreation, emails: dict[UUID, str]) -> RoundCreated:
    return RoundCreated(
        my_profiles=result.profiles,
        round_id=round_id,
        round_no=result.round_no,
        assignees=_team(emails, result.assignee_ids),
        assignee_version=result.assignee_version,
    )


async def _restore(
    db: AsyncSession, actor: sessions.Principal, previous: replay.RoundResult, request: replay.Request | None = None
) -> RequestResult:
    project = await rounds.project_for_replay(db, previous.round_id, await sessions.project_scope(db, actor))
    await project_access.project_for(db, actor, project)
    if request and previous.request != request:
        raise ContractFailureError('REQUEST_CHANGED')
    method, _, path = previous.request.operation.partition(f' {settings.console_api_path}/')
    match method, path.split('/'):
        case 'POST', ['projects', _, 'rounds']:
            result = StoredCreation.model_validate(previous.result)
            return _created(previous.round_id, result, await accounts.account_emails(db, result.assignee_ids))
        case 'POST', ['rounds', _, 'cases']:
            return CasesAdded.model_validate(previous.result)
        case 'PUT', ['rounds', _, 'assignees']:
            team = StoredTeam.model_validate(previous.result)
            return RoundAssignees(
                round_id=previous.round_id,
                assignees=_team(await accounts.account_emails(db, team.assignee_ids), team.assignee_ids),
                assignee_version=team.assignee_version,
                version=team.version,
            )
        case 'PUT', ['rounds', _, 'my-profiles', 'tc' | 'review']:
            return ChosenProfile.model_validate(previous.result)
        case 'POST', ['rounds', _, 'runs']:
            return await run_requests.restore(db, previous.request)
        case 'POST', ['runs', _, 'cancel']:
            return WaitingCancelled.model_validate(previous.result)
        case 'POST', ['runs', _, 'stop']:
            return StopView.model_validate(previous.result)
        case 'POST', ['runs', _, 'cleanup']:
            return Cleanup.model_validate(previous.result)
    raise RuntimeError('Unknown round replay operation')


async def request_result(db: AsyncSession, actor: sessions.Principal, key: str) -> RequestResult:
    await project_access.require_qa(db, actor, write=True, lookup=True)
    previous = await replay.find_round(db, actor.account.id, await replay.round_key(db, key))
    if previous is None:
        raise ContractFailureError('NOT_FOUND')
    return await _restore(db, actor, previous)


async def restore_request(
    db: AsyncSession, actor: sessions.Principal, previous: replay.RoundResult, request: replay.Request
) -> RequestResult:
    """Restore a stored request result after checking the actor may still read its project."""
    return await _restore(db, actor, previous, request)


async def create(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    project_id: UUID,
    body: RoundCreate,
    key: str,
    request_id: UUID,
    *,
    operation: str,
    now: datetime,
) -> RoundCreated:
    owner = identity.account_id
    users = sorted(body.assignee_ids or [owner])
    async with request_transaction(factory) as db:
        await accounts.lock_accounts(db, [owner, *users])
        actor = await sessions.recheck_session(db, identity, lock=False)
        await project_access.require_qa(db, actor, write=True)
        digest = await replay.round_key(db, key)
        request = replay.round_request(
            owner, operation, digest, body.model_dump(mode='json', by_alias=True, exclude_unset=True)
        )
        previous = await replay.find_round(db, owner, digest)
        if previous:
            restored = await _restore(db, actor, previous, request)
            assert isinstance(restored, RoundCreated)
            return restored
        project = await project_access.project_for(db, actor, project_id, lock=True)
        candidates = await accounts.eligible_readers(db, project_id)
        if not set(users) <= candidates.keys():
            raise ContractFailureError('NOT_FOUND')
        if len(await test_cases.case_labels(db, project_id, set(body.tc_ids))) != len(body.tc_ids):
            raise ContractFailureError('NOT_FOUND')
        choices = body.profiles or ProfileChoices()
        chosen = {role: profile_id for role, profile_id in choices if profile_id is not None}
        for profile_id in chosen.values():
            await _require_choosable(db, owner, profile_id)
        if body.defaults_revision is not None and project.sut_targets_version != body.defaults_revision:
            raise ContractFailureError('DEFAULTS_CHANGED')
        targets = await projects.list_targets(db, project_id)
        urls = body.sut_urls or {t.name: t.url for t in targets}
        if not urls:
            raise ContractFailureError('INVALID_PAYLOAD')
        refs = {
            t.name: str(t.test_account_version) for t in targets if t.test_account_version and urls.get(t.name) == t.url
        }
        round_id, no = await rounds.create(
            db,
            project_id,
            actor=owner,
            name=body.name,
            urls=urls,
            version=body.sut_version,
            refs=refs,
            users=users,
            cases=body.tc_ids,
            profiles=chosen,
            now=now,
        )
        audit.record_round_team(
            db,
            actor_id=owner,
            actor_role=actor.role,
            project_id=project_id,
            project_name=project.name,
            round_id=round_id,
            request_id=request_id,
            users=users,
            before=[],
            reason='created',
            version=1,
            now=now,
        )
        await changes_crud.record_changes(db, [(project_id, round_id, 1)], set(users), now)
        result = StoredCreation(profiles=_my_profiles(chosen), round_no=no, assignee_ids=users, assignee_version=1)
        replay.save(db, request, round_id=round_id, result=result.model_dump(mode='json', by_alias=True))
        return _created(round_id, result, candidates)


async def modify(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    round_id: UUID,
    body: AddCases | ReplaceAssignees,
    key: str,
    request_id: UUID,
    *,
    operation: str,
) -> RequestResult:
    owner = identity.account_id
    users = sorted(body.assignee_ids) if isinstance(body, ReplaceAssignees) else []
    async with request_transaction(factory) as db:
        await accounts.lock_accounts(db, [owner, *users])
        actor = await sessions.recheck_session(db, identity, lock=False)
        await project_access.require_qa(db, actor, write=True)
        digest = await replay.round_key(db, key)
        request = replay.round_request(owner, operation, digest, body.model_dump(mode='json', by_alias=True))
        previous = await replay.find_round(db, owner, digest)
        if previous:
            return await _restore(db, actor, previous, request)
        project = await rounds.project_for_replay(db, round_id, await sessions.project_scope(db, actor))
        row = await rounds.lock_open(db, project, round_id)
        info = await project_access.project_for(db, actor, project)
        await project_access.require_qa(db, actor, write=True)
        now = datetime.now(UTC)
        if isinstance(body, AddCases):
            ids = set(body.tc_ids)
            if len(await test_cases.case_labels(db, project, ids)) != len(ids):
                raise ContractFailureError('NOT_FOUND')
            current = await rounds.case_ids(db, project, round_id)
            result = CasesAdded(
                added=[i for i in body.tc_ids if i not in current], existing=[i for i in body.tc_ids if i in current]
            )
            if result.added:
                await rounds.update_round(db, project, row, owner, now, cases=result.added)
                await changes_crud.record_changes(db, [(project, round_id, row.version + 1)], set(), now)
            replay.save(db, request, round_id=round_id, result=result.model_dump(mode='json', by_alias=True))
            return result
        if row.assignee_version != body.expected_assignee_version:
            raise ContractFailureError('ASSIGNEES_CHANGED')
        candidates = await accounts.eligible_readers(db, project)
        if not set(users) <= candidates.keys():
            raise ContractFailureError('NOT_FOUND')
        changed = users != row.assignee_ids
        team = StoredTeam(
            assignee_ids=users, assignee_version=row.assignee_version + changed, version=row.version + changed
        )
        if changed:
            await rounds.update_round(db, project, row, owner, now, team=users)
            audit.record_round_team(
                db,
                actor_id=owner,
                actor_role=actor.role,
                project_id=project,
                project_name=info.name,
                round_id=round_id,
                request_id=request_id,
                users=users,
                before=row.assignee_ids,
                reason='manual',
                version=team.assignee_version,
                now=now,
            )
            await changes_crud.record_changes(
                db, [(project, round_id, team.version)], set(users) ^ set(row.assignee_ids), now
            )
        replay.save(db, request, round_id=round_id, result=team.model_dump(mode='json', by_alias=True))
        return RoundAssignees(
            round_id=round_id,
            assignees=_team(candidates, users),
            assignee_version=team.assignee_version,
            version=team.version,
        )


async def choose_profile(
    factory: SessionFactory,
    identity: sessions.SessionIdentity,
    round_id: UUID,
    role: runs.Role,
    body: ChooseProfile,
    key: str,
    *,
    operation: str,
) -> ChosenProfile:
    """Save the person's own choice for one role of a round.

    It is a personal setting, so the round keeps its version and activity and nothing is signalled or audited.
    """
    owner = identity.account_id
    async with request_transaction(factory) as db:
        await accounts.lock_accounts(db, [owner])
        actor = await sessions.recheck_session(db, identity, lock=False)
        await project_access.require_qa(db, actor, write=True)
        digest = await replay.round_key(db, key)
        request = replay.round_request(owner, operation, digest, body.model_dump(mode='json', by_alias=True))
        if previous := await replay.find_round(db, owner, digest):
            restored = await _restore(db, actor, previous, request)
            assert isinstance(restored, ChosenProfile)
            return restored
        project = await rounds.project_for_replay(db, round_id, await sessions.project_scope(db, actor))
        await project_access.project_for(db, actor, project)
        row = await rounds.lock_for_request(db, project, round_id, changes_round=False)
        if row.phase == 'finalized':
            raise ContractFailureError('ROUND_FROZEN')
        if body.profile_id is not None:
            await _require_choosable(db, owner, body.profile_id)
        await rounds.choose_profile(db, round_id, owner, role, body.profile_id)
        result = ChosenProfile(round_id=round_id, role=role, profile_id=body.profile_id)
        replay.save(db, request, round_id=round_id, result=result.model_dump(mode='json', by_alias=True))
        return result
