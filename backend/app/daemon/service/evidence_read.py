from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from backend.app.console.service import task_evidence
from backend.app.daemon.domain.control import ControlPlainError
from backend.app.user.service import daemon_control
from backend.app.user.service.daemon import Refusal
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

    from backend.core.evidence_reads import EvidenceReads
    from backend.database.db import SessionFactory


@dataclass(frozen=True, slots=True)
class Plan:
    request: task_evidence.ReadRequest
    grant: task_evidence.Grant


@dataclass(frozen=True, slots=True)
class Connection:
    token: object
    device_id: str
    device_epoch: int
    session_id: str


@dataclass(frozen=True, slots=True)
class Sent:
    data: bytes
    size: int
    last: bool


_FAILURES: dict[str, Literal['unavailable', 'evidence_unavailable']] = {
    'temp_full': 'unavailable',
    'storage_failed': 'unavailable',
    'object_differs': 'evidence_unavailable',
}


async def complete(
    factory: SessionFactory,
    plan: Plan,
    *,
    connection: Connection,
    reads: EvidenceReads,
    client: S3Client | None,
    bucket: str,
) -> Sent | str | ControlPlainError:
    chunk = await reads.chunk(plan.grant.original, plan.request.index, client=client, bucket=bucket)
    if isinstance(chunk, str):
        return _FAILURES[chunk]
    grant = plan.grant
    # Authorization may have ended during the download, and the last chunk must not be recorded without it.
    if chunk.waited_for_storage or grant.last:
        async with request_transaction(factory) as db:
            locked = await daemon_control.lock_control_credential(
                db, token=connection.token, device_id=connection.device_id, device_epoch=connection.device_epoch
            )
            if locked is None:
                return ControlPlainError(401, 'auth_expired', False)
            if isinstance(locked, Refusal):
                return locked.code
            session = await daemon_control.read_control_session(db, locked.owner_id, locked.epoch)
            if session is None or session.session_id != connection.session_id:
                return 'stale_session'
            current = await task_evidence.authorize(
                db, locked.owner_id, locked.epoch, plan.request, hold_round=grant.last
            )
            if isinstance(current, str):
                return current
            if grant.last:
                await task_evidence.record_sent(db, current, now=locked.now)
    return Sent(chunk.data, grant.original.size, grant.last)
