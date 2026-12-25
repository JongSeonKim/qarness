from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from backend.app.catalog.model import Project
from backend.app.console.crud import changes as changes_crud
from backend.app.console.model.changes import Change
from backend.app.proposal.model import Proposal
from backend.app.system.model import RequestReplay
from backend.app.user.model import (
    AgentProfile,
    DaemonObservation,
    DaemonOwner,
    DaemonPairing,
    DaemonRegistration,
    DaemonSession,
    ProviderPolicy,
)
from backend.app.user.service import add_human

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration

ENVIRONMENT = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/environment-contract.yaml').read_text(encoding='utf-8')
)


async def _owner(db: AsyncSession) -> tuple[UUID, DaemonOwner]:
    owner_id = await add_human(db, email=f'{uuid4()}@example.org', hashed_password='fixture', role='user')
    owner = await db.get_one(DaemonOwner, owner_id)
    return owner_id, owner


async def test_account_creation_inserts_the_daemon_owner_row(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Create the daemon owner in the same transaction as a human account."""
    async with isolated_db.begin() as db:
        owner_id = await add_human(db, email='owner-row@example.org', hashed_password='fixture', role='admin')
    async with isolated_db() as db:
        row = await db.get_one(DaemonOwner, owner_id)
        assert (row.last_epoch, row.view_version, row.setup_completed_at) == (0, 1, None)
        # The values of an account that never connected, so that its first connection counts as a change.
        assert (row.announced_connection, row.announced_session_id, row.view_due_at) == ('none', None, None)


async def test_daemon_owner_epoch_cannot_be_negative(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Reject a negative owner generation counter."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            (await db.get_one(DaemonOwner, owner_id)).last_epoch = -1


async def test_the_announced_connection_is_one_the_view_shows(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Accept each connection of the console view, and no session while there is no connection."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)

    async def announce(connection: str, session: str | None) -> None:
        async with isolated_db.begin() as db:
            row = await db.get_one(DaemonOwner, owner_id)
            row.announced_session_id = session
            row.announced_connection = connection

    for connection in ENVIRONMENT['$defs']['ConsoleView']['properties']['connection']['enum']:
        await announce(connection, None if connection == 'none' else 'session')
    with pytest.raises(IntegrityError, match='ck_daemon_owner_announced_connection'):
        await announce('pairing_pending', None)
    with pytest.raises(IntegrityError, match='ck_daemon_owner_announced_session'):
        await announce('none', 'session')


async def test_pairing_state_and_failure_reason_constraints(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Accept a failed pairing with a reason and reject a mismatched failure record."""
    now = datetime.now(UTC)
    pairing = DaemonPairing(
        id=uuid4(),
        intent='register',
        login_method='browser',
        device_id='D-1',
        device_name='모의 · Test',
        os='macos',
        arch='arm64',
        checked_at=now,
        expires_at=now,
        state='failed',
        fail_reason='expired',
    )
    async with isolated_db.begin() as db:
        db.add(pairing)

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonPairing(
                    id=uuid4(),
                    intent='register',
                    login_method='browser',
                    device_id='D-2',
                    device_name='모의 · Test',
                    os='macos',
                    arch='arm64',
                    checked_at=now,
                    expires_at=now,
                    state='prepared',
                    fail_reason='changed',
                )
            )


async def test_pairing_resume_reference_requires_a_positive_epoch(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Accept a resume owner and generation and reject a non-positive resume epoch."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    base = {
        'intent': 'resume',
        'login_method': 'browser',
        'device_id': 'D-resume',
        'device_name': '모의 · Resume',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': now,
        'expires_at': now,
        'resume_owner_id': owner_id,
    }
    async with isolated_db.begin() as db:
        db.add(DaemonPairing(id=uuid4(), state='prepared', resume_epoch=1, **base))
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(DaemonPairing(id=uuid4(), state='prepared', resume_epoch=0, **base))


async def test_pairing_resume_reference_is_a_pair_on_resume_requests_only(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Reject a lone resume owner or epoch and a resume reference on another intent."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    base = {
        'login_method': 'browser',
        'device_id': 'D-pair',
        'device_name': '모의 · Pair',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': now,
        'expires_at': now,
        'state': 'prepared',
    }
    async with isolated_db.begin() as db:
        db.add(DaemonPairing(id=uuid4(), intent='resume', **base))
    for values in (
        {'intent': 'resume', 'resume_owner_id': owner_id},
        {'intent': 'resume', 'resume_epoch': 1},
        {'intent': 'register', 'resume_owner_id': owner_id, 'resume_epoch': 1},
    ):
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                db.add(DaemonPairing(id=uuid4(), **base, **values))


async def test_pairing_code_hashes_are_unique_when_present(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Reject duplicate code, device-code and user-code hashes across pairings."""
    now = datetime.now(UTC)
    base = {
        'intent': 'register',
        'login_method': 'device_code',
        'device_id': 'D-hash',
        'device_name': '모의 · Hash',
        'os': 'macos',
        'arch': 'arm64',
        'checked_at': now,
        'expires_at': now,
        'state': 'prepared',
    }
    for field in ('code_hash', 'device_code_hash', 'user_code_hash'):
        digest = sha256(field.encode()).digest()
        async with isolated_db.begin() as db:
            db.add(DaemonPairing(id=uuid4(), **base, **{field: digest}))
        with pytest.raises(IntegrityError):
            async with isolated_db.begin() as db:
                db.add(DaemonPairing(id=uuid4(), **base, **{field: digest}))


async def test_active_registration_is_unique_per_owner(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Allow one active registration while retaining retired generation history."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)

    base = {
        'owner_id': owner_id,
        'device_id': 'D-1',
        'device_name': '모의 · Test',
        'os': 'macos',
        'arch': 'arm64',
        'approved_at': now,
        'credential_expires_at': now,
    }
    async with isolated_db.begin() as db:
        db.add(
            DaemonRegistration(
                epoch=1,
                credential_hash=sha256(b'credential-1').digest(),
                **base,
            )
        )

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonRegistration(
                    epoch=2,
                    credential_hash=sha256(b'credential-2').digest(),
                    **base,
                )
            )

    async with isolated_db.begin() as db:
        db.add(
            DaemonRegistration(
                epoch=2,
                credential_hash=sha256(b'credential-2').digest(),
                retired_at=now,
                retire_reason='replaced',
                **base,
            )
        )
    async with isolated_db() as db:
        active = await db.scalar(
            select(func.count()).select_from(DaemonRegistration).where(DaemonRegistration.owner_id == owner_id)
        )
        assert active == 2


async def test_daemon_session_requires_its_registration(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Enforce the registration foreign key."""
    now = datetime.now(UTC)
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonSession(
                    owner_id=uuid4(),
                    epoch=1,
                    session_id='session-1',
                    daemon_version='0.1.0+mock',
                    capabilities=[],
                    compatible=True,
                    started_at=now,
                )
            )


@pytest.mark.parametrize(
    'values',
    [
        {'kind': 'custom', 'revision': 0, 'name_key': 'a'},
        {'kind': 'custom', 'revision': 1, 'name_key': None, 'provider': 'codex', 'model': 'a'},
        {'kind': 'custom', 'revision': 1, 'name_key': 'taken', 'provider': 'codex', 'model': 'a'},
        {'kind': 'custom', 'revision': 1, 'name_key': 'a', 'provider': 'codex'},
        {'kind': 'custom', 'revision': 1, 'name_key': 'a', 'provider': 'claude_code', 'model': 'a'},
        {'kind': 'custom', 'revision': 1, 'name_key': 'a', 'provider': 'codex', 'model': 'a', 'effort': 'max'},
        {'kind': 'tc_default', 'revision': 0},
    ],
)
async def test_profile_values_and_names_are_constrained(
    isolated_db: async_sessionmaker[AsyncSession], values: dict[str, object]
) -> None:
    """Require a complete value once saved, and one built-in and one live custom name each."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
    custom = {'kind': 'custom', 'revision': 1, 'name_key': 'taken', 'provider': 'codex', 'model': 'a'}
    async with isolated_db.begin() as db:
        db.add(AgentProfile(id=uuid4(), owner_id=owner_id, name='old', archived_at=datetime.now(UTC), **custom))
        db.add(AgentProfile(id=uuid4(), owner_id=owner_id, name='live', **custom))

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(AgentProfile(id=uuid4(), owner_id=owner_id, name='new', **values))


@pytest.mark.parametrize(('provider', 'revision'), [('claude_code', 0), ('codex', -1)])
async def test_provider_policy_uses_web_provider_names_and_counts_up(
    isolated_db: async_sessionmaker[AsyncSession], provider: str, revision: int
) -> None:
    """Store a policy per web provider with a non-negative revision."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
        db.add(ProviderPolicy(owner_id=owner_id, provider='claude', revision=0, enabled=True))

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(ProviderPolicy(owner_id=owner_id, provider=provider, revision=revision, enabled=True))


async def test_observation_sequence_cannot_be_negative(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Keep zero for a session without an adopted heartbeat."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
        db.add(
            DaemonRegistration(
                owner_id=owner_id,
                epoch=1,
                device_id='D-1',
                device_name='모의 · Test',
                os='macos',
                arch='arm64',
                approved_at=now,
                credential_hash=sha256(b'credential').digest(),
                credential_expires_at=now,
            )
        )

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                DaemonObservation(
                    owner_id=owner_id,
                    epoch=1,
                    heartbeat_seq=-1,
                    last_seen_at=now,
                    observed_at=now,
                    isolation={},
                    isolation_observed_at=now,
                    providers=[],
                    capacity={},
                )
            )


@pytest.mark.parametrize(
    ('change_type', 'generation'),
    [('daemon.readiness_changed', None), ('daemon.readiness_changed', 0), ('round.changed', 1)],
)
async def test_only_pc_changes_carry_a_generation(
    isolated_db: async_sessionmaker[AsyncSession], change_type: str, generation: int | None
) -> None:
    """Require a positive generation on PC changes and none on the others."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
        await changes_crud.record_view_changes(db, owner_id, now, daemon=('daemon.profiles_changed', 1, 2))

    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(
                Change(
                    scope='self',
                    id=owner_id,
                    seq=100,
                    type=change_type,
                    entity_id=owner_id,
                    version=1,
                    generation=generation,
                    at=now,
                )
            )


async def test_a_provider_never_saved_cannot_be_off(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Accept a switched-off provider from its first revision and refuse one at revision zero."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
        db.add(ProviderPolicy(owner_id=owner_id, provider='claude', revision=1, enabled=False))
    with pytest.raises(IntegrityError, match='ck_provider_policy_unsaved_enabled'):
        async with isolated_db.begin() as db:
            db.add(ProviderPolicy(owner_id=owner_id, provider='codex', revision=0, enabled=False))


async def test_only_added_profiles_can_be_archived(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Keep the two built-in profiles of an account from being archived."""
    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
        db.add(
            AgentProfile(
                id=uuid4(),
                owner_id=owner_id,
                kind='custom',
                name='removed',
                name_key='removed',
                revision=1,
                provider='codex',
                model='a',
                archived_at=datetime.now(UTC),
            )
        )
    with pytest.raises(IntegrityError, match='ck_agent_profile_builtin_kept'):
        async with isolated_db.begin() as db:
            builtin = await db.scalar(
                select(AgentProfile).where(AgentProfile.owner_id == owner_id, AgentProfile.kind == 'tc_default')
            )
            assert builtin is not None
            builtin.archived_at = datetime.now(UTC)


async def test_one_account_keeps_one_settings_answer_per_key(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Refuse a second settings answer under a key, whatever the operation, but not another owner's or a proposal's."""

    def answer(owner_id: UUID, operation: str, proposal_id: UUID | None = None) -> RequestReplay:
        return RequestReplay(
            owner_id=owner_id,
            operation=operation,
            key_digest=b'k' * 32,
            body_digest=b'b' * 32,
            proposal_id=proposal_id,
            result=None if proposal_id else {},
        )

    async with isolated_db.begin() as db:
        owner_id, _ = await _owner(db)
        other, _ = await _owner(db)
        project = Project(id=uuid4(), project_key='QA', name='Replay fixture')
        db.add(project)
        await db.flush()
        proposal = Proposal(
            id=uuid4(),
            project_id=project.id,
            proposal_key='P-1',
            author_id=owner_id,
            submitter_kind='author_agent',
            entity='tc',
            operation='create',
            replacement={},
            reason='fixture',
            submitted_at=datetime.now(UTC),
            state='pending',
        )
        db.add(proposal)
        await db.flush()
        db.add_all([answer(owner_id, 'first'), answer(other, 'first'), answer(owner_id, 'proposal', proposal.id)])

    with pytest.raises(IntegrityError, match='uq_settings_replay'):
        async with isolated_db.begin() as db:
            db.add(answer(owner_id, 'second'))
