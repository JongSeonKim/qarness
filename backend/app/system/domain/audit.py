from dataclasses import dataclass
from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from enum import StrEnum
from typing import TYPE_CHECKING, Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

if TYPE_CHECKING:
    from collections.abc import Mapping

type ActorRole = Literal['admin', 'user']

NO_ACCOUNT_SOURCES = frozenset({'server_cli', 'operator', 'system', 'daemon', 'author'})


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
    TC_CATEGORY_CREATED = 'tc_category_created'
    TC_CATEGORY_RENAMED = 'tc_category_renamed'
    TC_CATEGORY_DELETED = 'tc_category_deleted'
    AUTHOR_KEY_ISSUED = 'author_key_issued'
    AUTHOR_KEY_ROTATED = 'author_key_rotated'
    AUTHOR_KEY_REVOKED = 'author_key_revoked'
    DAEMON_APPROVED = 'daemon_approved'
    DAEMON_REPLACED = 'daemon_replaced'
    DAEMON_REVOKED = 'daemon_revoked'
    SESSION_CONFLICT = 'session_conflict'
    DEFAULTS_SAVED = 'defaults_saved'
    DEFAULTS_APPLIED = 'defaults_applied'
    INSTALL_GUIDE_URL_CHANGED = 'install_guide_url_changed'
    ROUND_ASSIGNEES_CHANGED = 'round_assignees_changed'
    PROPOSAL_APPROVED = 'proposal_approved'
    PROPOSAL_REJECTED = 'proposal_rejected'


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


def stored_actor_role(actor_id: UUID | None, source: str, metadata: Mapping[str, object]) -> str | None:
    if actor_id is None:
        return None if source in NO_ACCOUNT_SOURCES else 'unknown'
    role = metadata.get('actorRole')
    if role == 'admin':
        return 'admin'
    if role == 'user':
        return 'user'
    return 'unknown'


def stored_project_name(project_id: UUID | None, metadata: Mapping[str, object]) -> str | None:
    if project_id is None:
        return None
    name = metadata.get('projectName')
    return name if isinstance(name, str) and name.strip() else None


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
    actor_role: str | None
    project_name: str | None
