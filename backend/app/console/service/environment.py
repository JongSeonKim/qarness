import asyncio
import json

from dataclasses import dataclass, replace
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal, cast

from backend.app.console.crud import changes as changes_crud
from backend.app.console.domain import environment as judgement
from backend.app.console.domain import inbox as inbox_rules
from backend.app.console.domain import workload as workload_rules
from backend.app.console.schema import environment as schema
from backend.app.console.service import inbox as inbox_service
from backend.app.execution.service import device_work as execution_work
from backend.app.review.service import device_work as review_work
from backend.app.user.service import daemon_control, daemon_view
from backend.common.daemon_contract import VIEW_SWEEP_INTERVAL_SECONDS
from backend.common.log import log
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from datetime import datetime
    from uuid import UUID

    from backend.app.execution.service import launches
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

type ViewChange = Literal['daemon.readiness_changed', 'daemon.profiles_changed']


async def read_environment(
    db: AsyncSession, actor_id: UUID, *, review_dispatch_enabled: bool
) -> schema.EnvironmentView:
    now = daemon_control.now_utc()
    facts = await daemon_view.read_environment_facts(db, actor_id, now=now, read_snapshot=True)
    return environment_view(
        facts,
        await _stopped_work(db, actor_id),
        now=now,
        review_dispatch_enabled=review_dispatch_enabled,
        active_jobs=await _active_jobs(db, actor_id),
    )


@dataclass(frozen=True, slots=True)
class StoppedWork:
    tc: Mapping[int, int]
    review: Mapping[int, int]


async def _stopped_work(db: AsyncSession, owner_id: UUID) -> StoppedWork:
    return StoppedWork(
        tc=await execution_work.stopped_by_generation(db, owner_id),
        review=await review_work.stopped_by_generation(db, owner_id),
    )


async def _active_jobs(db: AsyncSession, owner_id: UUID) -> int:
    running, _ = await execution_work.pending_work(db, owner_id)
    reviewing, _ = await review_work.pending_work(db, owner_id)
    return running + reviewing


def surroundings_of(facts: daemon_view.EnvironmentFacts, *, now: datetime) -> judgement.Surroundings:
    device = facts.device
    connection: judgement.Connection = device.connection if device is not None else 'none'
    awaiting = device.awaiting_kind if device is not None else None
    live = device if device is not None and connection == 'connected' else None
    report = live.report if live is not None else None
    received_at = live.report_received_at if live is not None else None

    settings = {setting.provider: setting for setting in facts.providers}
    providers: dict[judgement.WebProvider, judgement.ProviderState] = {}
    for web, daemon_name in judgement.WEB_PROVIDERS.items():
        setting = settings.get(web) or daemon_view.ProviderSetting.unsaved(web)
        reported = None
        if report is not None:
            reported = next((item for item in report.providers if item.provider == daemon_name), None)
        if report is None or received_at is None or reported is None:
            providers[web] = judgement.unobserved_provider(enabled=setting.enabled, revision=setting.revision)
            continue
        current = judgement.is_current(
            reported.observed_at, signal_observed_at=report.observed_at, received_at=received_at, now=now
        )
        providers[web] = judgement.provider_state(
            reported, current=current, enabled=setting.enabled, revision=setting.revision
        )

    isolation = judgement.IsolationState('unknown', None) if live is not None else None
    slots = None
    if report is not None and received_at is not None:
        isolation = judgement.isolation_state(report, received_at=received_at, now=now)
        slots = judgement.slot_state(report, received_at=received_at, now=now)
    return judgement.Surroundings(
        connection=connection,
        awaiting_first_hello=awaiting is not None,
        isolation=isolation,
        providers=providers,
        slots=slots,
    )


def environment_view(
    facts: daemon_view.EnvironmentFacts,
    stopped: StoppedWork,
    *,
    now: datetime,
    review_dispatch_enabled: bool,
    active_jobs: int = 0,
) -> schema.EnvironmentView:
    device = facts.device
    surroundings = surroundings_of(facts, now=now)
    connection = surroundings.connection
    awaiting = device.awaiting_kind if device is not None else None
    isolation, slots, providers = surroundings.isolation, surroundings.slots, surroundings.providers

    profiles: list[schema.SavedProfile | schema.UnsetProfile] = []
    default_choice = None
    for profile in facts.profiles:
        saved = _saved_choice(profile)
        if profile.kind == 'tc_default':
            default_choice = saved
        profiles.append(_profile(profile, saved, surroundings, review_dispatch_enabled=review_dispatch_enabled))

    optional: dict[str, Any] = {}
    if device is not None:
        optional.update(device_name=device.name, os=device.os, arch=device.arch)
        if device.daemon_version is not None:
            optional.update(environment_version=device.daemon_version)
    if isolation is not None:
        optional.update(isolation=schema.IsolationView(state=isolation.state, reason=isolation.reason))
    can_disconnect = connection not in ('none', 'disconnected')
    return schema.EnvironmentView(
        connection=connection,
        device_id=device.device_id if device is not None else None,
        generation=facts.last_epoch,
        last_seen_at=device.last_seen_at if device is not None else None,
        history=[
            schema.DeviceHistory(
                device_id=record.device_id,
                generation=record.generation,
                name=record.name,
                approved_at=record.approved_at,
                revoked_at=record.retired_at,
                stopped_tc=stopped.tc.get(record.generation, 0),
                stopped_review=stopped.review.get(record.generation, 0),
                can_disconnect=can_disconnect and record.retired_at is None,
            )
            for record in facts.history
        ],
        version=facts.view_version,
        update_reason=(
            cast('Any', device.update_reason) if device is not None and connection == 'update_required' else None
        ),
        reconnect_reason=device.reconnect_reason if device is not None else None,
        pending_pairing=(
            schema.AwaitingPairing(kind=awaiting, phase='connecting')
            if awaiting is not None and connection == 'unconfirmed'
            else None
        ),
        setup_completed_at=facts.setup_completed_at,
        review_held=not review_dispatch_enabled,
        active_jobs=active_jobs,
        slots=slots_view(slots),
        tc_execution=_execution(judgement.tc_execution(surroundings, default_choice)),
        providers=schema.Providers(codex=_provider(providers['codex']), claude=_provider(providers['claude'])),
        profiles=profiles,
        **optional,
    )


def _saved_choice(profile: daemon_view.ProfileRecord) -> judgement.SavedChoice | None:
    if profile.provider is None or profile.model is None:
        return None
    return judgement.SavedChoice(
        provider=cast('judgement.WebProvider', profile.provider),
        model=profile.model,
        effort=cast('judgement.Effort | None', profile.effort),
    )


def _profile(
    profile: daemon_view.ProfileRecord,
    saved: judgement.SavedChoice | None,
    surroundings: judgement.Surroundings,
    *,
    review_dispatch_enabled: bool,
) -> schema.SavedProfile | schema.UnsetProfile:
    if saved is None:
        return schema.UnsetProfile(
            profile_id=profile.profile_id, kind=cast('Any', profile.kind), revision=0, value=None
        )
    judged: dict[str, Any] = {}
    if profile.kind != 'review_default':
        judged['tc_execution'] = _execution(judgement.tc_execution(surroundings, saved))
    if profile.kind != 'tc_default':
        judged['review_readiness'] = judgement.review_readiness(
            surroundings, saved, dispatch_enabled=review_dispatch_enabled
        )
    return schema.SavedProfile(
        profile_id=profile.profile_id,
        kind=profile.kind,
        revision=profile.revision,
        value=schema.ProfileValue(
            name=profile.name,
            provider=saved.provider,
            model=saved.model,
            reasoning_effort=saved.effort,
            memo=profile.memo,
        ),
        **judged,
    )


def _execution(execution: judgement.Execution) -> schema.TcExecution:
    return schema.TcExecution(state=execution.state, reason=cast('Any', execution.reason))


def _provider(state: judgement.ProviderState) -> schema.ProviderView:
    return schema.ProviderView(
        installation=state.installation,
        cli_version=state.cli_version,
        enabled=state.enabled,
        revision=state.revision,
        login=state.login,
        quota='unknown',
        roles=schema.ProviderRoles(tc=state.roles['tc'], review=state.roles['review']),
        models=[
            schema.ModelOption(
                id=model.id,
                roles=list(model.roles),
                efforts=list(model.efforts),
                default_effort=model.default_effort,
            )
            for model in state.models
        ],
        checked_at=state.checked_at,
    )


def slots_view(slots: judgement.SlotState | None) -> schema.Slots | None:
    if slots is None:
        return None
    by_provider = {
        name: schema.SlotCapacity(used=use.used, total=use.total) if use is not None else None
        for name, use in slots.providers.items()
    }
    return schema.Slots(
        used=slots.pc.used,
        total=slots.pc.total,
        by_provider=schema.ProviderSlots(codex=by_provider['codex'], claude=by_provider['claude']),
        observed_at=slots.observed_at,
    )


def view_digest(view: schema.EnvironmentView) -> bytes:
    # Ignore timestamp changes alone to avoid triggering a refresh on every heartbeat.
    shown = view.model_dump(mode='json', by_alias=True, exclude_unset=True)
    del shown['version']
    # Job changes have their own signals. Exclude them from the PC state digest.
    shown.pop('activeJobs', None)
    shown['lastSeenAt'] = shown['lastSeenAt'] is not None
    for provider in shown['providers'].values():
        provider['checkedAt'] = provider['checkedAt'] is not None
    if shown['slots'] is not None:
        del shown['slots']['observedAt']
    return sha256(json.dumps(shown, sort_keys=True, separators=(',', ':')).encode()).digest()


def _setup_reached(facts: daemon_view.EnvironmentFacts, *, now: datetime, review_dispatch_enabled: bool) -> bool:
    saved = {profile.kind: _saved_choice(profile) for profile in facts.profiles if profile.kind != 'custom'}
    return judgement.setup_reached(
        surroundings_of(facts, now=now),
        tc=saved.get('tc_default'),
        review=saved.get('review_default'),
        review_dispatch_enabled=review_dispatch_enabled,
    )


async def publish_view(
    db: AsyncSession,
    owner_id: UUID,
    *,
    now: datetime,
    review_dispatch_enabled: bool,
    change: ViewChange = 'daemon.readiness_changed',
    changes: launches.Changes | None = None,
    inbox: Collection[UUID] = (),
    causes: Collection[workload_rules.Cause] = (),
    heartbeat: daemon_control.HeartbeatReceipt | None = None,
) -> None:
    # Flush under the daemon owner lock before calling. Pass all changes here so we lock runs and inbox items first,
    # then take all stream heads once in a consistent order. Acquire no business locks afterwards.
    facts = await daemon_view.read_environment_facts(db, owner_id, now=now)
    completed_at = None
    if facts.setup_completed_at is None and _setup_reached(
        facts, now=now, review_dispatch_enabled=review_dispatch_enabled
    ):
        completed_at = now
        facts = replace(facts, setup_completed_at=now)
    stopped = await _stopped_work(db, owner_id)
    digest = view_digest(environment_view(facts, stopped, now=now, review_dispatch_enabled=review_dispatch_enabled))
    current = _link(facts)
    announced = judgement.Link(cast('judgement.Connection', facts.announced_connection), facts.announced_session_id)
    shift = judgement.link_shift(announced, current)
    workload: set[workload_rules.Cause] = set(causes)
    if shift == 'connection':
        workload.add('connection')
    if heartbeat is not None and heartbeat.stored:
        workload |= _slot_causes(heartbeat.replaced, facts, now=now)
    runs = []
    if shift is not None:
        runs = await execution_work.raise_link_versions(db, owner_id, unsettled_only=shift == 'session')
    told = set(inbox)
    advanced = await daemon_view.save_view(
        db,
        owner_id,
        digest,
        due_at=_view_due(facts, now=now),
        announced_connection=current.connection,
        announced_session_id=current.session_id,
        setup_completed_at=completed_at,
    )
    if changes is not None:
        runs = [*changes.runs, *runs]
        workload |= changes.work
        told |= await inbox_service.note_runs(db, owner_id, changes.runs, now)
    if shift == 'connection' and current.connection == 'connected':
        told |= await inbox_service.withdraw_stalled(db, owner_id, now)
    if (device := facts.device) is not None:
        told |= await inbox_service.deliver_stalled(
            db,
            owner_id,
            device.connection,
            heard_at=device.last_seen_at,
            approved_at=facts.history[0].approved_at,
            now=now,
        )
    await changes_crud.record_view_changes(
        db,
        owner_id,
        now,
        daemon=None if advanced is None else (change, *advanced),
        workload=workload,
        rounds=[(item.project_id, item.round_id, item.version) for item in changes.rounds] if changes else [],
        runs=[(run.project_id, run.run_id, run.version) for run in runs],
        inbox=told,
    )


def _slot_causes(
    replaced: daemon_control.ReceivedReport | None, facts: daemon_view.EnvironmentFacts, *, now: datetime
) -> set[workload_rules.Cause]:
    before = None
    if replaced is not None:
        before = judgement.slot_state(replaced.report, received_at=replaced.received_at, now=now)
    return workload_rules.slot_causes(before, surroundings_of(facts, now=now).slots)


def _link(facts: daemon_view.EnvironmentFacts) -> judgement.Link:
    device = facts.device
    if device is None or device.connection == 'none':
        return judgement.Link('none', None)
    return judgement.Link(device.connection, device.session_id)


def _view_due(facts: daemon_view.EnvironmentFacts, *, now: datetime) -> datetime | None:
    bases: list[tuple[judgement.ViewBasis, datetime | None]] = []
    device = facts.device
    if device is not None:
        # Stalled waits still need a deadline after the PC disconnects.
        lost_at = inbox_rules.connection_lost_at(heard_at=device.last_seen_at, approved_at=facts.history[0].approved_at)
        bases.append(('connection_lost_at', lost_at))
    if device is not None and device.connection != 'disconnected':
        bases += [
            ('last_heard_at', device.last_seen_at),
            ('first_hello_pending_since', device.first_hello_pending_since),
            ('credential_expires_at', device.credential_expires_at),
        ]
        if (report := device.report) is not None:
            bases += [
                ('isolation_observed_at', report.isolation_observed_at),
                ('capacity_observed_at', report.observed_at),
                *(('provider_observed_at', provider.observed_at) for provider in report.providers),
            ]
    return judgement.view_due(bases, now=now)


async def _sweep_owner(sessions: SessionFactory, owner_id: UUID, *, review_dispatch_enabled: bool) -> None:
    async with request_transaction(sessions) as db:
        # Read the clock under lock to avoid postponing a change. The next sweep retries busy owners still due.
        if await daemon_view.lock_view_if_free(db, owner_id):
            await publish_view(
                db, owner_id, now=daemon_control.now_utc(), review_dispatch_enabled=review_dispatch_enabled
            )


async def check_every_view(sessions: SessionFactory) -> None:
    # A restart can change readiness before the next scheduled check.
    async with request_transaction(sessions) as db:
        await daemon_view.mark_registered_views_due(db, daemon_control.now_utc())


async def sweep_views(sessions: SessionFactory, *, review_dispatch_enabled: bool) -> None:
    async with request_transaction(sessions) as db:
        owner_ids = await daemon_view.list_due_owners(db, daemon_control.now_utc())
    for owner_id in owner_ids:
        try:
            await _sweep_owner(sessions, owner_id, review_dispatch_enabled=review_dispatch_enabled)
        except Exception as exc:
            log.warning('PC state sweep will be retried: {}', type(exc).__name__)


async def watch_views(sessions: SessionFactory, *, review_dispatch_enabled: bool) -> None:
    started = False
    while True:
        await asyncio.sleep(VIEW_SWEEP_INTERVAL_SECONDS)
        try:
            if not started:
                await check_every_view(sessions)
                started = True
            await sweep_views(sessions, review_dispatch_enabled=review_dispatch_enabled)
        except Exception as exc:
            log.warning('PC state sweep will be retried: {}', type(exc).__name__)
