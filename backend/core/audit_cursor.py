from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request


@dataclass(frozen=True, slots=True)
class AuditCursorSettings:
    instance_id: str
    cursor_key: bytes | None = field(repr=False)


def _audit_cursor_settings(request: Request) -> AuditCursorSettings:
    return request.app.state.audit_cursor_settings


CurrentAuditCursorSettings = Annotated[AuditCursorSettings, Depends(_audit_cursor_settings)]
