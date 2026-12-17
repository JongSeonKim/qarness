from dataclasses import dataclass
from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from enum import StrEnum
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]


class AuditEvent(StrEnum):
    FIRST_ADMIN_CREATED = 'first_admin_created'
    USER_CREATED = 'user_created'
    PASSWORD_RESET_ADMIN = 'password_reset_admin'
    PASSWORD_RESET_CLI = 'password_reset_cli'
    LOGIN = 'login'
    PASSWORD_CHANGED = 'password_changed'
    ACCOUNT_DISABLED = 'account_disabled'
    ACCOUNT_ENABLED = 'account_enabled'
    ROLE_CHANGED = 'role_changed'
    PROJECT_ACCESS_CHANGED = 'project_access_changed'
    PROJECT_CREATED = 'project_created'
    PROJECT_UPDATED = 'project_updated'
    PROJECT_DELETE_REJECTED = 'project_delete_rejected'
    AUTHOR_KEY_ISSUED = 'author_key_issued'
    AUTHOR_KEY_ROTATED = 'author_key_rotated'
    AUTHOR_KEY_REVOKED = 'author_key_revoked'
    DAEMON_APPROVED = 'daemon_approved'
    DAEMON_REPLACED = 'daemon_replaced'
    DAEMON_REVOKED = 'daemon_revoked'
    SESSION_CONFLICT = 'session_conflict'
    DEFAULTS_SAVED = 'defaults_saved'
    DEFAULTS_APPLIED = 'defaults_applied'
    RELEASE_CHECKED = 'release_checked'
    RELEASE_APPROVED = 'release_approved'
    RELEASE_DISABLED = 'release_disabled'
    INSTALL_GUIDE_URL_CHANGED = 'install_guide_url_changed'
    ROUND_ASSIGNEES_CHANGED = 'round_assignees_changed'


class AuditOutcome(StrEnum):
    SUCCESS = 'success'
    REJECTED = 'rejected'
    DELIVERY_FAILED = 'delivery_failed'
    FAILED = 'failed'


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditFilter:
    event: AuditEvent | None
    request_id: UUID | None
    outcome: AuditOutcome | None
    user_id: UUID | None
    project_id: UUID | None


@dataclass(frozen=True, slots=True)
class AuditPosition:
    at: datetime
    id: UUID


@dataclass(frozen=True, slots=True)
class AuditRecord:
    id: UUID
    at: datetime
    source: str
    event: str
    outcome: str
    subject_type: str | None
    request_id: UUID
    actor_id: UUID | None
    subject_id: UUID | None
    project_id: UUID | None
    reason_code: str | None
