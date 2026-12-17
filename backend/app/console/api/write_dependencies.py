from typing import Annotated
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

from fastapi import Depends, Request

from backend.app.console.schema import ChangeOwnPassword, ChangeTemporaryPassword, CreateUser, ReissuePassword
from backend.app.console.schema.catalog import (
    CaseChange,
    CaseInput,
    ChangeRole,
    CreateProject,
    ProjectAssignments,
    ProjectName,
    TargetListChange,
    ToolChange,
    ToolInput,
)
from backend.app.user.security import AuthorizedWrite, authorize_write
from backend.database.db import CurrentSessionFactory  # ruff:ignore[typing-only-first-party-import]

PasswordChange = ChangeOwnPassword | ChangeTemporaryPassword

# Declare each path parameter here so FastAPI validates it before authorization,
# even when the endpoint also needs the validated ID for its use case.


async def _password_command(
    request: Request, db_sessions: CurrentSessionFactory, body: PasswordChange
) -> AuthorizedWrite[PasswordChange]:
    return await authorize_write(request, db_sessions, body, restricted_ok=True)


async def _new_user(
    request: Request, db_sessions: CurrentSessionFactory, body: CreateUser
) -> AuthorizedWrite[CreateUser]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _reissue(
    request: Request, db_sessions: CurrentSessionFactory, body: ReissuePassword, user_id: UUID
) -> AuthorizedWrite[ReissuePassword]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _new_project(
    request: Request, db_sessions: CurrentSessionFactory, body: CreateProject
) -> AuthorizedWrite[CreateProject]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _project_rename(
    request: Request, db_sessions: CurrentSessionFactory, body: ProjectName, project_id: UUID
) -> AuthorizedWrite[ProjectName]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _sut_targets_write(
    request: Request, db_sessions: CurrentSessionFactory, body: TargetListChange, project_id: UUID
) -> AuthorizedWrite[TargetListChange]:
    return await authorize_write(request, db_sessions, body, permission='console.project.manage', admin=True)


async def _assignments_write(
    request: Request, db_sessions: CurrentSessionFactory, body: ProjectAssignments, account_id: UUID
) -> AuthorizedWrite[ProjectAssignments]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _role_write(
    request: Request, db_sessions: CurrentSessionFactory, body: ChangeRole, account_id: UUID
) -> AuthorizedWrite[ChangeRole]:
    return await authorize_write(request, db_sessions, body, permission='console.user.manage', admin=True)


async def _new_case(
    request: Request, db_sessions: CurrentSessionFactory, body: CaseInput, project_id: UUID
) -> AuthorizedWrite[CaseInput]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _case_edit(
    request: Request, db_sessions: CurrentSessionFactory, body: CaseChange, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[CaseChange]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _new_tool(
    request: Request, db_sessions: CurrentSessionFactory, body: ToolInput, project_id: UUID
) -> AuthorizedWrite[ToolInput]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


async def _tool_edit(
    request: Request, db_sessions: CurrentSessionFactory, body: ToolChange, project_id: UUID, item_id: UUID
) -> AuthorizedWrite[ToolChange]:
    return await authorize_write(request, db_sessions, body, permission='console.qa.write')


PasswordCommand = Annotated[AuthorizedWrite[PasswordChange], Depends(_password_command)]
NewUser = Annotated[AuthorizedWrite[CreateUser], Depends(_new_user)]
Reissue = Annotated[AuthorizedWrite[ReissuePassword], Depends(_reissue)]
NewProject = Annotated[AuthorizedWrite[CreateProject], Depends(_new_project)]
ProjectRename = Annotated[AuthorizedWrite[ProjectName], Depends(_project_rename)]
SutTargetsWrite = Annotated[AuthorizedWrite[TargetListChange], Depends(_sut_targets_write)]
AssignmentsWrite = Annotated[AuthorizedWrite[ProjectAssignments], Depends(_assignments_write)]
RoleWrite = Annotated[AuthorizedWrite[ChangeRole], Depends(_role_write)]
NewCase = Annotated[AuthorizedWrite[CaseInput], Depends(_new_case)]
CaseEdit = Annotated[AuthorizedWrite[CaseChange], Depends(_case_edit)]
NewTool = Annotated[AuthorizedWrite[ToolInput], Depends(_new_tool)]
ToolEdit = Annotated[AuthorizedWrite[ToolChange], Depends(_tool_edit)]
