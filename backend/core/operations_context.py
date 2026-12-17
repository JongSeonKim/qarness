from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import Depends, Request

if TYPE_CHECKING:
    from backend.core.system_checks import SystemChecks


@dataclass(frozen=True, slots=True)
class AuditContext:
    instance_id: str
    cursor_key: bytes | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class SystemContext:
    checks: SystemChecks
    channel: Literal['test', 'production']


def _audit_context(request: Request) -> AuditContext:
    return request.app.state.audit_context


def _system_context(request: Request) -> SystemContext:
    return request.app.state.system_context


CurrentAuditContext = Annotated[AuditContext, Depends(_audit_context)]
CurrentSystemContext = Annotated[SystemContext, Depends(_system_context)]
