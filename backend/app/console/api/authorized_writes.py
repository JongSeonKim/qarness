from typing import Annotated, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from fastapi import Depends, Header, Request

from backend.app.console.schema.daemon_pairing import Approval, DeviceCode
from backend.app.console.schema.environment import Revoke
from backend.app.console.schema.inbox import InboxChange
from backend.app.console.schema.profile_settings import ArchiveProfile, CreateProfile, ProviderChange, UpdateProfile
from backend.app.console.schema.rounds import (
    AddCases,
    Batch,
    CancelWaiting,
    ChooseProfile,
    Reason,
    ReplaceAssignees,
    RoundCreate,
)
from backend.app.user.security.session import AuthorizedWrite, authorize_write
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import CurrentSessionFactory  # ruff:ignore[typing-only-first-party-import]

# Declare each path parameter here so FastAPI validates it before authorization,
# even when the endpoint also needs the validated ID for its use case.


async def _change_inbox(
    request: Request, db_sessions: CurrentSessionFactory, body: InboxChange, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[InboxChange]:
    return await authorize_write(request, db_sessions, body)


ChangeInboxWrite = Annotated[AuthorizedWrite[InboxChange], Depends(_change_inbox)]


async def _create_round(
    request: Request,
    factory: CurrentSessionFactory,
    project_id: UUID,
    body: RoundCreate,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[RoundCreate, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


RoundWrite = Annotated[AuthorizedWrite[tuple[RoundCreate, str]], Depends(_create_round)]


async def _cancel_run(
    request: Request,
    factory: CurrentSessionFactory,
    run_id: UUID,
    body: CancelWaiting,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[CancelWaiting, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


CancelRunWrite = Annotated[AuthorizedWrite[tuple[CancelWaiting, str]], Depends(_cancel_run)]


async def _stop_run(
    request: Request,
    factory: CurrentSessionFactory,
    run_id: UUID,
    body: Reason,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[Reason, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


StopRunWrite = Annotated[AuthorizedWrite[tuple[Reason, str]], Depends(_stop_run)]


async def _clean_up_run(
    request: Request,
    factory: CurrentSessionFactory,
    run_id: UUID,
    body: Reason,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[Reason, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


CleanUpRunWrite = Annotated[AuthorizedWrite[tuple[Reason, str]], Depends(_clean_up_run)]


async def _add_cases(
    request: Request,
    factory: CurrentSessionFactory,
    round_id: UUID,
    body: AddCases,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[AddCases, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


AddCasesWrite = Annotated[AuthorizedWrite[tuple[AddCases, str]], Depends(_add_cases)]


async def _request_runs(
    request: Request,
    factory: CurrentSessionFactory,
    round_id: UUID,
    body: Batch,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[Batch, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


RequestRunsWrite = Annotated[AuthorizedWrite[tuple[Batch, str]], Depends(_request_runs)]


async def _choose_profile(
    request: Request,
    factory: CurrentSessionFactory,
    round_id: UUID,
    role: Literal['tc', 'review'],
    body: ChooseProfile,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[ChooseProfile, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


ChooseProfileWrite = Annotated[AuthorizedWrite[tuple[ChooseProfile, str]], Depends(_choose_profile)]


async def _replace_assignees(
    request: Request,
    factory: CurrentSessionFactory,
    round_id: UUID,
    body: ReplaceAssignees,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[ReplaceAssignees, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key), human_only=True)


ReplaceAssigneesWrite = Annotated[AuthorizedWrite[tuple[ReplaceAssignees, str]], Depends(_replace_assignees)]


async def _approve_pairing(
    request: Request, db_sessions: CurrentSessionFactory, pairing_id: str, body: Approval
) -> AuthorizedWrite[Approval]:
    return await authorize_write(request, db_sessions, body, human_only=True)


async def _enter_device_code(
    request: Request, db_sessions: CurrentSessionFactory, body: DeviceCode
) -> AuthorizedWrite[DeviceCode]:
    return await authorize_write(request, db_sessions, body, human_only=True)


async def _cancel_pairing(
    request: Request, db_sessions: CurrentSessionFactory, pairing_id: str
) -> AuthorizedWrite[None]:
    return await authorize_write(request, db_sessions, None, human_only=True)


PairingApproveWrite = Annotated[AuthorizedWrite[Approval], Depends(_approve_pairing)]
PairingCancelWrite = Annotated[AuthorizedWrite[None], Depends(_cancel_pairing)]
DeviceCodeWrite = Annotated[AuthorizedWrite[DeviceCode], Depends(_enter_device_code)]


async def _authorize_keyed[Body](
    request: Request, factory: CurrentSessionFactory, body: Body, idempotency_key: str
) -> AuthorizedWrite[tuple[Body, str]]:
    if not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(request, factory, (body, idempotency_key))


async def _create_profile(
    request: Request,
    factory: CurrentSessionFactory,
    body: CreateProfile,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[CreateProfile, str]]:
    return await _authorize_keyed(request, factory, body, idempotency_key)


async def _update_profile(
    request: Request,
    factory: CurrentSessionFactory,
    profile_id: UUID,
    body: UpdateProfile,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[UpdateProfile, str]]:
    return await _authorize_keyed(request, factory, body, idempotency_key)


async def _archive_profile(
    request: Request,
    factory: CurrentSessionFactory,
    profile_id: UUID,
    body: ArchiveProfile,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[ArchiveProfile, str]]:
    return await _authorize_keyed(request, factory, body, idempotency_key)


async def _change_provider(
    request: Request,
    factory: CurrentSessionFactory,
    provider: str,
    body: ProviderChange,
    idempotency_key: Annotated[str, Header()],
) -> AuthorizedWrite[tuple[ProviderChange, str]]:
    return await _authorize_keyed(request, factory, body, idempotency_key)


CreateProfileWrite = Annotated[AuthorizedWrite[tuple[CreateProfile, str]], Depends(_create_profile)]
UpdateProfileWrite = Annotated[AuthorizedWrite[tuple[UpdateProfile, str]], Depends(_update_profile)]
ArchiveProfileWrite = Annotated[AuthorizedWrite[tuple[ArchiveProfile, str]], Depends(_archive_profile)]
ProviderChangeWrite = Annotated[AuthorizedWrite[tuple[ProviderChange, str]], Depends(_change_provider)]


async def _revoke_device(request: Request, factory: CurrentSessionFactory, body: Revoke) -> AuthorizedWrite[Revoke]:
    return await authorize_write(request, factory, body)


RevokeDeviceWrite = Annotated[AuthorizedWrite[Revoke], Depends(_revoke_device)]
