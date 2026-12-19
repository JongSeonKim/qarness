from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    Field,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from backend.app.user.service import PASSWORD_MAX_LENGTH, normalize_human_email, validate_human_password
from backend.common.schema import WireModel as WireModel
from backend.common.schema import WireOutput as WireOutput


def require_email_format(value: str) -> str:
    if '@' not in value:
        raise ValueError('Invalid email address')
    return value


EmailInput = Annotated[
    str,
    StringConstraints(min_length=3, max_length=254),
    AfterValidator(normalize_human_email),
    Field(json_schema_extra={'format': 'email'}),
]

EmailOutput = Annotated[
    str,
    StringConstraints(min_length=3, max_length=254),
    AfterValidator(require_email_format),
    Field(json_schema_extra={'format': 'email'}),
]
PasswordInput = Annotated[
    str,
    StringConstraints(min_length=1, max_length=1024),
    Field(json_schema_extra={'writeOnly': True}),
]
NewPassword = Annotated[
    PasswordInput,
    StringConstraints(min_length=8, max_length=PASSWORD_MAX_LENGTH),
    AfterValidator(validate_human_password),
    Field(
        description='Contains at least one ASCII letter and one ASCII digit.',
        json_schema_extra={
            'allOf': [
                {'pattern': '[A-Za-z]'},
                {'pattern': '[0-9]'},
                {'not': {'pattern': r'[\uD800-\uDFFF]'}},
            ]
        },
    ),
]


class Login(WireModel):
    email: EmailInput
    password: PasswordInput = Field(repr=False)


class LoginResult(WireOutput):
    user_id: UUID
    must_change_password: bool


class ChangeTemporaryPassword(WireModel):
    new_password: NewPassword = Field(repr=False)


class ChangeOwnPassword(ChangeTemporaryPassword):
    current_password: PasswordInput = Field(repr=False)


class CreateUser(WireModel):
    email: EmailInput
    project_ids: list[UUID] = Field(default_factory=list, json_schema_extra={'uniqueItems': True})

    @field_validator('project_ids')
    @classmethod
    def validate_projects(cls, ids: list[UUID]) -> list[UUID]:
        if len(ids) != len(set(ids)):
            raise ValueError('Project IDs must be unique')
        return ids


class ReissuePassword(WireModel):
    expected_version: StrictInt = Field(ge=1)


class User(WireOutput):
    user_id: UUID
    email: str
    role: Literal['admin', 'user']
    status: Literal['active', 'disabled']
    must_change_password: bool
    expires_at: datetime | None
    version: int

    @model_validator(mode='after')
    def validate_password_expiry(self) -> User:
        if self.must_change_password != (self.expires_at is not None):
            raise ValueError('Only a temporary password has an expiry')
        return self


class TemporaryPassword(WireOutput):
    user_id: UUID
    temporary_password: str = Field(repr=False, min_length=16, max_length=16, pattern=r'^[A-HJ-NP-Za-km-z2-9_-]{16}$')
    expires_at: datetime
    version: int


class AccessibleProject(WireOutput):
    id: UUID
    key: str = Field(pattern=r'^[A-Z][A-Z0-9]{1,11}$')
    name: str = Field(min_length=1)


class AdminCounts(WireOutput):
    active_admin_count: int = Field(ge=1)


class CurrentUser(WireOutput):
    id: UUID
    email: str
    role: Literal['admin', 'user']
    is_admin: bool
    all_projects_access: bool
    accessible_projects: list[AccessibleProject]
    admin_counts: AdminCounts | None

    @model_validator(mode='after')
    def validate_project_access(self) -> CurrentUser:
        admin = self.role == 'admin'
        if self.is_admin != admin or self.all_projects_access != admin or (self.admin_counts is not None) != admin:
            raise ValueError('Account flags and admin counts must match the role')
        if admin and self.accessible_projects:
            raise ValueError('Administrators access every project without an assignment list')
        if len({project.id for project in self.accessible_projects}) != len(self.accessible_projects):
            raise ValueError('Accessible projects must be unique')
        return self
