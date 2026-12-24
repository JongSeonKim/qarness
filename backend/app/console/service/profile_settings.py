"""Save the signed-in person's Agent profiles and provider switches.

Each write is judged against what their PC offers now and commits the value, its audit record, the stored answer for
a resent request and one change signal together. Rows are locked in the order account, daemon owner, provider,
profile; the time is taken once the first two are held.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from backend.app.console.domain import environment as judgement
from backend.app.console.schema import profile_settings as schema
from backend.app.console.service import environment
from backend.app.execution.service import provider_use as run_provider_use
from backend.app.review.service import provider_use as review_provider_use
from backend.app.system.service import audit, replay
from backend.app.user.service import accounts, sessions
from backend.app.user.service import daemon as user_daemon
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime
    from uuid import UUID

    from backend.app.user.service.sessions import SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

_ROLES: dict[str, tuple[judgement.WebRole, ...]] = {
    'tc_default': ('tc',),
    'review_default': ('review',),
    'custom': ('tc', 'review'),
}
# A provider whose installation or login nobody currently knows cannot be shown as signed in.
_FAULT_CODES: dict[judgement.CandidateFault, str] = {
    'provider_disabled': 'PROVIDER_DISABLED',
    'provider_not_installed': 'PROVIDER_NOT_INSTALLED',
    'tc_unknown': 'LOGIN_REQUIRED',
    'login_required': 'LOGIN_REQUIRED',
    'model_unavailable': 'INVALID_MODEL',
    'effort_unsupported': 'INVALID_EFFORT',
}


@dataclass(frozen=True, slots=True)
class SettingsRequest:
    """Who asked, under which idempotency key, and how this deployment judges reviews."""

    identity: SessionIdentity
    operation: str
    key: str
    request_id: UUID
    review_dispatch_enabled: bool


async def _save(
    factory: SessionFactory,
    request: SettingsRequest,
    body: schema.CurrentPc,
    apply: Callable[[AsyncSession, UUID, datetime], Awaitable[dict[str, object]]],
) -> dict[str, object]:
    """Apply one write once: a resent request gets the first answer and changes nothing."""
    async with request_transaction(factory) as db:
        actor = await sessions.recheck_session(db, request.identity)
        owner_id = actor.account.id
        await user_daemon.lock_view(db, owner_id)
        sent = replay.settings_request(
            owner_id, request.operation, request.key, body.model_dump(mode='json', by_alias=True, exclude_unset=True)
        )
        if (first := await replay.find_settings(db, sent)) is not None:
            return first
        now = user_daemon.now_utc()
        result = await apply(db, owner_id, now)
        audit.record_defaults_saved(db, actor_id=owner_id, actor_role=actor.role, request_id=request.request_id, at=now)
        replay.save(db, sent, result=result)
        await db.flush()
        await environment.publish_view(
            db,
            owner_id,
            now=now,
            review_dispatch_enabled=request.review_dispatch_enabled,
            change='daemon.profiles_changed',
        )
    return result


async def _current_pc(
    db: AsyncSession, owner_id: UUID, body: schema.CurrentPc, *, now: datetime
) -> tuple[user_daemon.EnvironmentFacts, judgement.Surroundings]:
    """Require that the screen's PC is still the registered one and is connected."""
    facts = await user_daemon.read_environment_facts(db, owner_id, now=now)
    device = facts.device
    if device is None or (body.generation, body.device_id) != (facts.last_epoch, device.device_id):
        raise ContractFailureError('STALE_GENERATION')
    if device.connection == 'update_required':
        raise ContractFailureError('UPDATE_REQUIRED')
    if device.connection != 'connected':
        raise ContractFailureError('NOT_CONNECTED')
    return facts, environment.surroundings_of(facts, now=now)


def _require_offered(surroundings: judgement.Surroundings, value: schema.BuiltinSettings, kind: str) -> None:
    choice = judgement.SavedChoice(value.provider, value.model, value.reasoning_effort)
    if fault := judgement.candidate_fault(choice, surroundings.providers, _ROLES[kind]):
        raise ContractFailureError(_FAULT_CODES[fault])


async def _own_profile(
    db: AsyncSession, owner_id: UUID, profile_id: UUID, *, lock: bool = False
) -> accounts.ProfileRecord:
    profile = await accounts.find_profile(db, owner_id, profile_id, lock=lock)
    if profile is None:
        raise ContractFailureError('NOT_FOUND')
    return profile


async def create_profile(
    factory: SessionFactory, request: SettingsRequest, body: schema.CreateProfile
) -> schema.ProfileSaved:
    async def apply(db: AsyncSession, owner_id: UUID, now: datetime) -> dict[str, object]:
        _, surroundings = await _current_pc(db, owner_id, body, now=now)
        value = body.value
        await user_daemon.lock_provider_setting(db, owner_id, value.provider)
        _require_offered(surroundings, value, 'custom')
        if await accounts.profile_name_taken(db, owner_id, value.name):
            raise ContractFailureError('PROFILE_NAME_TAKEN')
        profile_id = await accounts.add_profile(
            db,
            owner_id,
            name=value.name,
            provider=value.provider,
            model=value.model,
            effort=value.reasoning_effort,
            memo=value.memo,
        )
        return {'profileId': str(profile_id), 'revision': 1}

    return schema.ProfileSaved.model_validate(await _save(factory, request, body, apply))


async def update_profile(
    factory: SessionFactory, request: SettingsRequest, profile_id: UUID, body: schema.UpdateProfile
) -> schema.ProfileSaved:
    async def apply(db: AsyncSession, owner_id: UUID, now: datetime) -> dict[str, object]:
        value = body.value
        added = value if isinstance(value, schema.ProfileInput) else None
        # A profile's kind never changes, so the payload's shape is judged before anything is locked.
        if ((await _own_profile(db, owner_id, profile_id)).kind == 'custom') != (added is not None):
            raise ContractFailureError('INVALID_PAYLOAD')
        _, surroundings = await _current_pc(db, owner_id, body, now=now)
        await user_daemon.lock_provider_setting(db, owner_id, value.provider)
        profile = await _own_profile(db, owner_id, profile_id, lock=True)
        if profile.revision != body.expected_revision:
            raise ContractFailureError('STALE_REVISION')
        _require_offered(surroundings, value, profile.kind)
        if added is not None and await accounts.profile_name_taken(db, owner_id, added.name, keeping=profile_id):
            raise ContractFailureError('PROFILE_NAME_TAKEN')
        revision = await accounts.update_profile(
            db,
            owner_id,
            profile_id,
            provider=value.provider,
            model=value.model,
            effort=value.reasoning_effort,
            name=added.name if added is not None else None,
            memo=added.memo if added is not None else None,
        )
        return {'profileId': str(profile_id), 'revision': revision}

    return schema.ProfileSaved.model_validate(await _save(factory, request, body, apply))


async def archive_profile(
    factory: SessionFactory, request: SettingsRequest, profile_id: UUID, body: schema.ArchiveProfile
) -> None:
    async def apply(db: AsyncSession, owner_id: UUID, now: datetime) -> dict[str, object]:
        await _own_profile(db, owner_id, profile_id)
        await _current_pc(db, owner_id, body, now=now)
        profile = await _own_profile(db, owner_id, profile_id, lock=True)
        if profile.kind != 'custom':
            raise ContractFailureError('BUILTIN_PROFILE')
        if profile.revision != body.expected_revision:
            raise ContractFailureError('STALE_REVISION')
        await accounts.archive_profile(db, owner_id, profile_id, now=now)
        return {}

    await _save(factory, request, body, apply)


async def change_provider(
    factory: SessionFactory, request: SettingsRequest, provider: str, body: schema.ProviderChange
) -> None:
    """Switch one provider on or off without touching saved profiles, logins or history."""
    if provider not in judgement.WEB_PROVIDERS:
        raise ContractFailureError('NOT_FOUND')

    async def apply(db: AsyncSession, owner_id: UUID, now: datetime) -> dict[str, object]:
        facts, _ = await _current_pc(db, owner_id, body, now=now)
        setting = await user_daemon.lock_provider_setting(db, owner_id, provider)
        if setting.revision != body.expected_revision:
            raise ContractFailureError('STALE_REVISION')
        if not body.enabled:
            builtins = await accounts.lock_builtin_profiles(db, owner_id)
            if await run_provider_use.provider_in_use(
                db, owner_id, provider
            ) or await review_provider_use.provider_in_use(db, owner_id, provider):
                raise ContractFailureError('PROVIDER_IN_USE')
            # What the person confirmed must still be what switching off would affect.
            affected = {_ROLES[profile.kind][0] for profile in builtins if profile.provider == provider}
            if affected != set(body.acknowledged_defaults):
                raise ContractFailureError('STALE_REVISION')
        elif not setting.enabled:
            await user_daemon.require_report_after(
                db, owner_id, facts.last_epoch, judgement.WEB_PROVIDERS[cast('judgement.WebProvider', provider)], now
            )
        await user_daemon.save_provider_setting(
            db, owner_id, user_daemon.ProviderSetting(provider, setting.revision + 1, body.enabled)
        )
        return {}

    await _save(factory, request, body, apply)
