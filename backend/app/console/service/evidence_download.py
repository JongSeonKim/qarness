"""Relay one registered evidence original after checking the caller may read its run."""

import asyncio
import hashlib

from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.console.service import project_access
from backend.app.execution.service import artifacts
from backend.common.exception.contract_failure import ContractFailureError
from backend.common.log import log
from backend.core import storage
from backend.database.db import begin_read_snapshot, request_transaction
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from uuid import UUID

    from mypy_boto3_s3 import S3Client

    from backend.app.user.service.sessions import Principal
    from backend.database.db import SessionFactory


@dataclass(frozen=True, slots=True)
class Download:
    """The original bytes and the response headers the contract names."""

    content: bytes
    name: str
    content_type: str


async def read(
    factory: SessionFactory,
    actor: Principal,
    run_id: UUID,
    evidence_id: UUID,
    *,
    storage_client: S3Client | None,
    bucket: str,
) -> Download:
    """Check access and the registered file in a short transaction, then read and verify the object."""
    async with request_transaction(factory) as db:
        await begin_read_snapshot(db)
        await project_access.require_qa(db, actor)
        original = await artifacts.evidence_original(db, run_id, evidence_id)
        if original is None:
            raise ContractFailureError('NOT_FOUND')
        await project_access.project_for(db, actor, original.project_id)
    if storage_client is None:
        raise ContractFailureError('STORAGE_UNAVAILABLE')
    try:
        raw = await run_to_completion(
            asyncio.to_thread(
                storage.get_object,
                storage_client,
                bucket,
                original.object_key,
                original.size,
            )
        )
    except Exception as exc:
        log.warning('Could not read a registered evidence object ({})', type(exc).__name__)
        raise ContractFailureError('STORAGE_UNAVAILABLE') from None
    if len(raw) != original.size or hashlib.sha256(raw).digest() != original.sha256:
        log.warning('A registered evidence object did not match its stored length or digest')
        raise ContractFailureError('STORAGE_UNAVAILABLE')
    return Download(raw, original.name, original.content_type)
