from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from backend.app.user import model as user_model
from backend.app.user.crud import accounts as accounts_crud
from backend.app.user.domain.accounts import AccountIdentity as AccountIdentity
from backend.app.user.domain.accounts import AccountState, AccountSummary, profile_name_key
from backend.app.user.domain.accounts import ProfileRecord as ProfileRecord
from backend.app.user.domain.accounts import WebRole as WebRole
from backend.app.user.domain.errors import AccountEmailInUseError as AccountEmailInUseError
from backend.app.user.domain.errors import AccountLockBusyError as AccountLockBusyError
from backend.app.user.domain.errors import LastAdminRequiredError as LastAdminRequiredError
from backend.app.user.service import add_human, passwords

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession


type LockedAccounts = dict[UUID, AccountSummary]


def account_state(row: user_model.Account) -> AccountState:
    return AccountState(
        row.id,
        row.email_norm,
        row.status,
        row.session_epoch,
        row.must_change_password,
        row.temporary_password_expires_at,
        row.password_hash,
        row.temporary_password_used_at,
    )


def _summary(row: user_model.Account) -> AccountSummary:
    return AccountSummary(
        row.id,
        row.email_norm,
        row.status,
        row.session_epoch,
        row.must_change_password,
        row.temporary_password_expires_at,
    )


async def find_human(db: AsyncSession, email: str, *, lock: bool = False) -> AccountState | None:
    row = await accounts_crud.find_human(db, email, lock=lock)
    return account_state(row) if row is not None else None


async def find_human_role(db: AsyncSession, account_id: UUID) -> WebRole | None:
    role = await accounts_crud.find_human_role(db, account_id)
    return role if role in ('admin', 'user') else None


async def lock_accounts(db: AsyncSession, ids: list[UUID], *, nowait: bool = False) -> LockedAccounts:
    rows = await accounts_crud.lock_accounts(db, ids, nowait=nowait)
    return {account_id: _summary(account) for account_id, account in rows.items()}


async def list_humans(db: AsyncSession) -> list[tuple[AccountSummary, str]]:
    return [(_summary(account), role) for account, role in await accounts_crud.list_humans(db)]


async def project_members(db: AsyncSession, project_id: UUID) -> list[AccountSummary]:
    return [_summary(account) for account in await accounts_crud.project_members(db, project_id)]


async def count_active_admins(db: AsyncSession) -> int:
    return await accounts_crud.count_active_admins(db)


async def is_web_account(db: AsyncSession, account_id: UUID) -> bool:
    return await accounts_crud.is_web_account(db, account_id)


async def account_email(db: AsyncSession, account_id: UUID) -> str:
    email = await accounts_crud.read_account_email(db, account_id)
    assert email is not None
    return email


async def account_emails(db: AsyncSession, account_ids: Collection[UUID]) -> dict[UUID, str]:
    ids = list(dict.fromkeys(account_ids))
    if not ids:
        return {}
    return await accounts_crud.read_account_emails(db, ids)


async def consume_temporary_password(db: AsyncSession, account_id: UUID, now: datetime) -> None:
    (await accounts_crud.read_account(db, account_id)).temporary_password_used_at = now


async def activate(db: AsyncSession, account_id: UUID) -> None:
    (await accounts_crud.read_account(db, account_id)).status = 'active'


async def create_temporary_user(
    db: AsyncSession, *, email: str, hashed: str, projects: list[UUID], now: datetime
) -> UUID:
    account_id = await add_human(
        db, email=email, hashed_password=hashed, role='user', temporary_until=now + passwords.TEMPORARY_TTL
    )
    accounts_crud.assign_projects(db, account_id, projects)
    return account_id


async def reset_temporary(db: AsyncSession, account_id: UUID, *, hashed: str, now: datetime) -> int:
    return (await passwords.replace_password(db, account_id, hashed=hashed, temporary=True, now=now)).session_epoch


async def replace_project_assignments(db: AsyncSession, account_id: UUID, project_ids: set[UUID]) -> set[UUID]:
    return await accounts_crud.replace_project_assignments(db, account_id, project_ids)


async def all_project_assignments(db: AsyncSession) -> dict[UUID, list[UUID]]:
    return await accounts_crud.all_project_assignments(db)


async def list_profiles(db: AsyncSession, account_id: UUID) -> list[ProfileRecord]:
    """The account's profiles that were not removed, the two built-in ones first."""
    return [_profile_record(profile) for profile in await accounts_crud.list_live_profiles(db, account_id)]


def _profile_record(profile: user_model.AgentProfile) -> ProfileRecord:
    return ProfileRecord(
        profile_id=profile.id,
        kind=cast("Literal['tc_default', 'review_default', 'custom']", profile.kind),
        name=profile.name,
        revision=profile.revision,
        provider=profile.provider,
        model=profile.model,
        effort=profile.effort,
        memo=profile.memo,
    )


async def find_profile(
    db: AsyncSession, account_id: UUID, profile_id: UUID, *, lock: bool = False
) -> ProfileRecord | None:
    """One of the account's own profiles that was not removed."""
    row = await accounts_crud.find_live_profile(db, account_id, profile_id, lock=lock)
    return _profile_record(row) if row is not None else None


async def lock_builtin_profiles(db: AsyncSession, account_id: UUID) -> list[ProfileRecord]:
    return [_profile_record(row) for row in await accounts_crud.lock_builtin_profiles(db, account_id)]


async def profile_name_taken(db: AsyncSession, account_id: UUID, name: str, *, keeping: UUID | None = None) -> bool:
    """Whether another added profile that was not removed already goes by this name."""
    owner = await accounts_crud.custom_name_owner(db, account_id, profile_name_key(name))
    return owner is not None and owner != keeping


async def add_profile(
    db: AsyncSession, account_id: UUID, *, name: str, provider: str, model: str, effort: str | None, memo: str
) -> UUID:
    profile_id = uuid4()
    accounts_crud.insert_profile(
        db,
        user_model.AgentProfile(
            id=profile_id,
            owner_id=account_id,
            kind='custom',
            name=name,
            name_key=profile_name_key(name),
            revision=1,
            provider=provider,
            model=model,
            effort=effort,
            memo=memo,
        ),
    )
    await db.flush()
    return profile_id


async def update_profile(
    db: AsyncSession,
    account_id: UUID,
    profile_id: UUID,
    *,
    provider: str,
    model: str,
    effort: str | None,
    name: str | None = None,
    memo: str | None = None,
) -> int:
    """Replace the value of a locked profile and return its new revision; only an added one has a name and memo."""
    row = await accounts_crud.find_live_profile(db, account_id, profile_id)
    assert row is not None
    row.provider = provider
    row.model = model
    row.effort = effort
    if name is not None:
        row.name = name
        row.name_key = profile_name_key(name)
    if memo is not None:
        row.memo = memo
    row.revision += 1
    await db.flush()
    return row.revision


async def archive_profile(db: AsyncSession, account_id: UUID, profile_id: UUID, *, now: datetime) -> None:
    row = await accounts_crud.find_live_profile(db, account_id, profile_id)
    assert row is not None
    row.archived_at = now
    await db.flush()


async def change_human_role(db: AsyncSession, target: AccountSummary, role: str) -> bool:
    admin = await accounts_crud.has_admin_role(db, target.id)
    if admin == (role == 'admin'):
        return False
    if admin and target.status == 'active' and await accounts_crud.count_active_admins(db) == 1:
        raise LastAdminRequiredError
    await accounts_crud.replace_human_role(db, target.id, role)
    return True


async def eligible_readers(db: AsyncSession, project_id: UUID) -> dict[UUID, str]:
    return await accounts_crud.eligible_readers(db, project_id)


async def managers(db: AsyncSession, project: UUID) -> set[UUID]:
    return set(await accounts_crud.eligible_readers(db, project, 'console.project.manage'))


async def disable(db: AsyncSession, target: AccountSummary) -> None:
    if (
        target.status == 'active'
        and await accounts_crud.has_admin_role(db, target.id)
        and await count_active_admins(db) == 1
    ):
        raise LastAdminRequiredError
    (await accounts_crud.read_account(db, target.id)).status = 'disabled'
