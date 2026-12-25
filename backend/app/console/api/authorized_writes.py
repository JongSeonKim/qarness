from typing import Annotated, Literal, NamedTuple
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from fastapi import Depends, Header, Request

from backend.app.console.schema import ChangeOwnPassword, ChangeTemporaryPassword, CreateUser, ReissuePassword
from backend.app.console.schema.author_keys import CurrentKey
from backend.app.console.schema.catalog import (
    CaseChange,
    CaseInput,
    CategoryCreate,
    CategoryDelete,
    CategoryRename,
    ChangeRole,
    CreateProject,
    ProjectAssignments,
    ProjectName,
    TargetListChange,
    ToolChange,
    ToolInput,
)
from backend.app.console.schema.daemon_pairing import Approval, DeviceCode
from backend.app.console.schema.environment import Revoke
from backend.app.console.schema.inbox import InboxChange
from backend.app.console.schema.profile_settings import ArchiveProfile, CreateProfile, ProviderChange, UpdateProfile
from backend.app.console.schema.proposals import ProposalDecision  # ruff:ignore[typing-only-first-party-import]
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

PasswordChange = ChangeOwnPassword | ChangeTemporaryPassword

# Declare each path parameter here so FastAPI validates it before authorization,
# even when the endpoint also needs the validated ID for its use case.


async def _change_password(
    request: Request, db_sessions: CurrentSessionFactory, body: PasswordChange
) -> AuthorizedWrite[PasswordChange]:
    return await authorize_write(request, db_sessions, body, restricted_ok=True)


async def _create_user(
    request: Request, db_sessions: CurrentSessionFactory, body: CreateUser
) -> AuthorizedWrite[CreateUser]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _reissue_password(
    request: Request, db_sessions: CurrentSessionFactory, body: ReissuePassword, user_id: UUID
) -> AuthorizedWrite[ReissuePassword]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _create_project(
    request: Request, db_sessions: CurrentSessionFactory, body: CreateProject
) -> AuthorizedWrite[CreateProject]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _rename_project(
    request: Request, db_sessions: CurrentSessionFactory, body: ProjectName, project_id: UUID
) -> AuthorizedWrite[ProjectName]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _replace_sut_targets(
    request: Request, db_sessions: CurrentSessionFactory, body: TargetListChange, project_id: UUID
) -> AuthorizedWrite[TargetListChange]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _change_project_assignments(
    request: Request, db_sessions: CurrentSessionFactory, body: ProjectAssignments, account_id: UUID
) -> AuthorizedWrite[ProjectAssignments]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _change_role(
    request: Request, db_sessions: CurrentSessionFactory, body: ChangeRole, account_id: UUID
) -> AuthorizedWrite[ChangeRole]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _create_case(
    request: Request, db_sessions: CurrentSessionFactory, body: CaseInput, project_id: UUID
) -> AuthorizedWrite[CaseInput]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _edit_case(
    request: Request, db_sessions: CurrentSessionFactory, body: CaseChange, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[CaseChange]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _create_category(
    request: Request, db_sessions: CurrentSessionFactory, body: CategoryCreate, project_id: UUID
) -> AuthorizedWrite[CategoryCreate]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _rename_category(
    request: Request, db_sessions: CurrentSessionFactory, body: CategoryRename, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[CategoryRename]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _delete_category(
    request: Request, db_sessions: CurrentSessionFactory, body: CategoryDelete, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[CategoryDelete]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _create_tool(
    request: Request, db_sessions: CurrentSessionFactory, body: ToolInput, project_id: UUID
) -> AuthorizedWrite[ToolInput]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _edit_tool(
    request: Request, db_sessions: CurrentSessionFactory, body: ToolChange, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[ToolChange]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _change_inbox(
    request: Request, db_sessions: CurrentSessionFactory, body: InboxChange, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[InboxChange]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.read')


ChangeInboxWrite = Annotated[AuthorizedWrite[InboxChange], Depends(_change_inbox)]
ChangePasswordWrite = Annotated[AuthorizedWrite[PasswordChange], Depends(_change_password)]
CreateUserWrite = Annotated[AuthorizedWrite[CreateUser], Depends(_create_user)]
ReissuePasswordWrite = Annotated[AuthorizedWrite[ReissuePassword], Depends(_reissue_password)]
CreateProjectWrite = Annotated[AuthorizedWrite[CreateProject], Depends(_create_project)]
RenameProjectWrite = Annotated[AuthorizedWrite[ProjectName], Depends(_rename_project)]
ReplaceSutTargetsWrite = Annotated[AuthorizedWrite[TargetListChange], Depends(_replace_sut_targets)]
ChangeProjectAssignmentsWrite = Annotated[AuthorizedWrite[ProjectAssignments], Depends(_change_project_assignments)]
ChangeRoleWrite = Annotated[AuthorizedWrite[ChangeRole], Depends(_change_role)]
CreateCaseWrite = Annotated[AuthorizedWrite[CaseInput], Depends(_create_case)]
EditCaseWrite = Annotated[AuthorizedWrite[CaseChange], Depends(_edit_case)]
CreateCategoryWrite = Annotated[AuthorizedWrite[CategoryCreate], Depends(_create_category)]
RenameCategoryWrite = Annotated[AuthorizedWrite[CategoryRename], Depends(_rename_category)]
DeleteCategoryWrite = Annotated[AuthorizedWrite[CategoryDelete], Depends(_delete_category)]
CreateToolWrite = Annotated[AuthorizedWrite[ToolInput], Depends(_create_tool)]
EditToolWrite = Annotated[AuthorizedWrite[ToolChange], Depends(_edit_tool)]


async def _issue_author_key(request: Request, db_sessions: CurrentSessionFactory) -> AuthorizedWrite[None]:
    command = await authorize_write(request, db_sessions, None)
    if await request.body():
        raise ContractFailureError('FORBIDDEN')
    return command


async def _write_author_key(
    request: Request, db_sessions: CurrentSessionFactory, body: CurrentKey
) -> AuthorizedWrite[CurrentKey]:
    return await authorize_write(request, db_sessions, body)


IssueAuthorKeyWrite = Annotated[AuthorizedWrite[None], Depends(_issue_author_key)]
AuthorKeyWrite = Annotated[AuthorizedWrite[CurrentKey], Depends(_write_author_key)]


class DecisionInput(NamedTuple):
    proposal: ProposalDecision
    key: str


async def _decide_proposal(
    request: Request,
    db_sessions: CurrentSessionFactory,
    proposal_id: UUID,
    body: ProposalDecision,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> AuthorizedWrite[DecisionInput]:
    if idempotency_key is None or not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    return await authorize_write(
        request,
        db_sessions,
        DecisionInput(body, idempotency_key),
        permission='console.qa.write',
        human_only=True,
    )


ProposalDecisionWrite = Annotated[AuthorizedWrite[DecisionInput], Depends(_decide_proposal)]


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
