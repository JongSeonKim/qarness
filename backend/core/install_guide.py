import asyncio
import fcntl
import os

from datetime import UTC, datetime
from html import escape
from typing import TYPE_CHECKING
from uuid import uuid4

import msgspec

from backend.app.system.service import install_guide
from backend.common.log import log
from backend.database.db import request_transaction
from backend.database.errors import DatabaseOperationError

if TYPE_CHECKING:
    from pathlib import Path
    from uuid import UUID

    from sqlalchemy.ext.asyncio import async_sessionmaker

    from backend.database import AsyncSession


def render_help(template: str | None, guide: install_guide.GuideSetting) -> str | None:
    if template is None:
        return None
    content = '<p>설치 도구 주소를 관리자에게 확인하세요.</p>'
    if guide.url is not None and guide.host is not None:
        content = (
            f'<p><a href="{escape(guide.url, quote=True)}" target="_blank" rel="noopener noreferrer">'
            f'설치 도구 받기</a> <span>({escape(guide.host)})</span></p>'
        )
    return template.replace('<!-- INSTALL_GUIDE_LINK -->', content)


def record_deployment(
    path: Path,
    guide: install_guide.GuideSetting,
    *,
    instance_id: str,
    at: datetime,
    operator: str | None,
    request_id: UUID | None = None,
) -> list[install_guide.GuideDeployment]:
    descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, 'a+b') as record:
        fcntl.flock(record, fcntl.LOCK_EX)
        record.seek(0)
        history = [msgspec.json.decode(line, type=install_guide.GuideDeployment) for line in record if line.strip()]
        history = [event for event in history if event.instance_id == instance_id]
        fingerprint = guide.fingerprint
        previous = history[-1] if history else None
        outcome = 'rejected' if guide.rejected else 'success'
        previous_state = (previous.outcome, previous.fingerprint) if previous else ('success', None)
        if (outcome, fingerprint) == previous_state or any(entry.request_id == request_id for entry in history):
            return history

        previous_fingerprint = next(
            (entry.fingerprint for entry in reversed(history) if entry.outcome == 'success'),
            None,
        )
        entry = install_guide.GuideDeployment(
            instance_id,
            request_id or uuid4(),
            at,
            operator,
            previous_fingerprint,
            fingerprint,
            outcome,
        )
        record.write(msgspec.json.encode(entry) + b'\n')
        record.flush()
        os.fsync(record.fileno())
        return [*history, entry]


async def sync_deployments(
    sessions: async_sessionmaker[AsyncSession],
    path: Path,
    guide: install_guide.GuideSetting,
    *,
    instance_id: str,
    operator: str | None,
    request_id: UUID | None,
) -> None:
    pending: list[install_guide.GuideDeployment] | None = None
    while True:
        try:
            if pending is None:
                pending = await asyncio.to_thread(
                    record_deployment,
                    path,
                    guide,
                    instance_id=instance_id,
                    at=datetime.now(UTC),
                    operator=operator,
                    request_id=request_id,
                )
            if pending:
                async with request_transaction(sessions) as db:
                    for event in pending:
                        await install_guide.import_deployment(db, event)
        except DatabaseOperationError, OSError, msgspec.DecodeError:
            log.warning('Install guide deployment audit will be retried')
            await asyncio.sleep(30)
        else:
            return
