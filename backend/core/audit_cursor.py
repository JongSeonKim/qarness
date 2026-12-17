from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request


@dataclass(frozen=True, slots=True)
class AuditContext:
    instance_id: str
    cursor_key: bytes | None = field(repr=False)


def _audit_context(request: Request) -> AuditContext:
    return request.app.state.audit_context


CurrentAuditContext = Annotated[AuditContext, Depends(_audit_context)]
