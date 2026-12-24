"""Finish one upload after its precheck: the object store is used without a transaction, then the file is registered."""

import asyncio

from dataclasses import replace
from typing import TYPE_CHECKING

from backend.app.console.service import task_artifacts
from backend.app.user.service import daemon as user_daemon
from backend.app.user.service.daemon import Refusal
from backend.common.log import log
from backend.core import storage
from backend.database.db import session_transaction
from backend.database.errors import is_refused_by_server
from backend.database.rollback_cleanup import undo_if_rolled_back

if TYPE_CHECKING:
    from uuid import UUID

    from mypy_boto3_s3 import S3Client

    from backend.core.evidence_uploads import EvidenceUploads
    from backend.database.db import SessionFactory


async def _lookup(
    factory: SessionFactory,
    plan: task_artifacts.FinishPlan,
    file: task_artifacts.FileOutcome,
) -> task_artifacts.Outcome:
    try:
        async with factory() as db:
            async with db.begin():
                return await task_artifacts.finish_lookup(db, plan, file)
    except Exception:
        return task_artifacts.Outcome(error='unavailable')


async def _register(
    factory: SessionFactory,
    plan: task_artifacts.FinishPlan,
    file: task_artifacts.FileOutcome,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
    upload_client: S3Client | None,
    bucket: str,
) -> task_artifacts.Outcome:
    object_key = file.object_key
    object_deleted = False

    def undo() -> None:
        nonlocal object_deleted
        if object_key is not None and upload_client is not None:
            storage.delete_object(upload_client, bucket, object_key)
            object_deleted = True

    outcome: task_artifacts.Outcome
    try:
        async with factory() as db:
            async with session_transaction(db):
                await db.begin()
                if object_key is not None and upload_client is not None:
                    undo_if_rolled_back(db, undo)
                locked = await user_daemon.lock_control_credential(
                    db, token=token, device_id=device_id, device_epoch=device_epoch
                )
                if locked is None or isinstance(locked, Refusal):
                    outcome = task_artifacts.Outcome(
                        error='auth_expired' if locked is None else locked.code,
                        delete_object=object_key is not None,
                        cleanup_temp=True,
                    )
                else:
                    outcome = await task_artifacts.finish_register(
                        db, locked.owner_id, locked.epoch, plan, file, now=locked.now
                    )
    except Exception as exc:
        if is_refused_by_server(exc):
            outcome = task_artifacts.Outcome(error='unavailable')
        else:
            outcome = await _lookup(factory, plan, file)
    if object_deleted and outcome.delete_object:
        outcome = replace(outcome, delete_object=False)
    return outcome


async def _cleanup(
    outcome: task_artifacts.Outcome,
    *,
    upload_key: tuple[UUID, int, str],
    object_key: str | None,
    plan: task_artifacts.FinishPlan,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> None:
    if outcome.delete_object and object_key is not None and upload_client is not None:
        try:
            await asyncio.to_thread(storage.delete_object, upload_client, bucket, object_key)
        except Exception as exc:
            log.warning('Could not remove an unreferenced evidence object ({})', type(exc).__name__)
    if outcome.cleanup_temp:
        await asyncio.to_thread(uploads.discard, upload_key, round_no=plan.upload_round, upload_id=plan.upload_id)


async def complete(
    factory: SessionFactory,
    plan: task_artifacts.FinishPlan,
    *,
    token: object,
    device_id: str,
    device_epoch: int,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
) -> task_artifacts.Outcome:
    """Check the received file, register it under the PC's registration, and remove what nothing refers to."""
    file = await task_artifacts.finish_file(
        plan, uploads=uploads, upload_client=upload_client, bucket=bucket, now=user_daemon.now_utc()
    )
    if isinstance(file, task_artifacts.Outcome):
        return file
    outcome = await _register(
        factory,
        plan,
        file,
        token=token,
        device_id=device_id,
        device_epoch=device_epoch,
        upload_client=upload_client,
        bucket=bucket,
    )
    await _cleanup(
        outcome,
        upload_key=(plan.key.job_id, plan.key.assignment_no, plan.artifact_id),
        object_key=file.object_key,
        plan=plan,
        uploads=uploads,
        upload_client=upload_client,
        bucket=bucket,
    )
    return outcome
