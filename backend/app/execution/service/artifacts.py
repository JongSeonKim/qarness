"""Receive the files a confirmed result lists, keep them, and settle their run."""

import asyncio
import builtins  # ruff:ignore[typing-only-standard-library-import]
import hashlib

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4

from backend.app.execution.crud import artifacts as artifacts_crud
from backend.app.execution.crud import dispatch as dispatch_crud
from backend.app.execution.crud import rounds as rounds_crud
from backend.app.execution.domain import artifacts as rules
from backend.app.execution.domain import evidence
from backend.app.execution.model import results as result_model
from backend.app.execution.service import results, rounds
from backend.app.execution.service.dispatch import RunChange
from backend.app.execution.service.launches import Changes, Key, RoundChange
from backend.common.daemon_contract import EVIDENCE_LOOKUP_LOCK_TIMEOUT_MS
from backend.common.log import log
from backend.core import storage
from backend.database.rollback_cleanup import undo_if_rolled_back
from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from datetime import datetime

    from mypy_boto3_s3 import S3Client

    from backend.core.evidence_uploads import EvidenceUploads
    from backend.database import AsyncSession


@dataclass(frozen=True, slots=True)
class Outcome:
    """The answer to one artifact operation, with what it changed."""

    body: dict[str, object] | None = None
    error: str | None = None
    changes: Changes = field(default_factory=Changes)
    judged: results.Judged | None = None
    delete_object: bool = False
    cleanup_temp: bool = False


@dataclass(frozen=True, slots=True)
class FinishPlan:
    """What a finish needs to check outside a transaction and register in a fresh one."""

    key: Key
    ran: results.Ran
    result: dict[str, object]
    round_id: UUID
    project_id: UUID
    artifact_id: str
    step_id: str
    upload_id: str
    upload_round: int
    declared_size: int
    form: Literal['png', 'txt']


@dataclass(frozen=True, slots=True)
class FileOutcome:
    """The result of checking one uploaded file and, when registered, putting its object."""

    state: Literal['registered', 'quarantined', 'missing'] | None = None
    reason: str | None = None
    bytes: int | None = None
    sha256: builtins.bytes | None = None
    evidence_id: UUID | None = None
    object_key: str | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceOriginal:
    """A registered original file with where it is stored and what it must contain."""

    project_id: UUID
    object_key: str
    size: int
    sha256: builtins.bytes
    name: str
    media_type: str
    content_type: str


def _upload_state(artifact_id: str, upload_id: str | None, state: str) -> dict[str, object]:
    return {'artifact_id': artifact_id, 'upload_id': upload_id, 'state': rules.upload_state(state)}


def _declared(spec: dict[str, object]) -> dict[str, str]:
    entries = cast('list[dict[str, object]]', spec.get('artifacts', []))
    return {str(entry['artifact_id']): str(entry['path']) for entry in entries}


def _discard_upload_round(
    uploads: EvidenceUploads,
    upload_key: tuple[UUID, int, str],
    round_no: int,
    upload_id: str,
) -> None:
    uploads.discard(upload_key, round_no=round_no, upload_id=upload_id)


async def _discard_temp(
    uploads: EvidenceUploads,
    upload_key: tuple[UUID, int, str],
    *,
    round_no: int | None = None,
    upload_id: str | None = None,
) -> None:
    await run_to_completion(asyncio.to_thread(uploads.discard, upload_key, round_no=round_no, upload_id=upload_id))


async def _phase(db: AsyncSession, found: Any) -> rules.SlotPhase:
    closed_at = found.closed_at
    result_hash = found.result_hash
    if closed_at is None:
        return 'open' if result_hash is not None else 'before_result'
    pending = await artifacts_crud.pending_count(db, cast('UUID', found.job_id), found.no)
    return rules.phase(closed=closed_at is not None, result_accepted=result_hash is not None, has_pending=pending > 0)


async def _offer(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    changes_round: bool,
) -> Any | None:
    found = await artifacts_crud.offer(db, owner_id, epoch, key.job_id, key.attempt_id, key.assignment_no)
    if found is None:
        return None
    await rounds_crud.lock_round(db, found.project_id, found.round_id, read=not changes_round, key_share=changes_round)
    return await artifacts_crud.offer(db, owner_id, epoch, key.job_id, key.attempt_id, key.assignment_no)


def _ran(found: Any) -> results.Ran:
    launch_id = found.launch_id
    assert launch_id is not None
    spec = cast('dict[str, object]', found.spec)
    return results.Ran(
        job_id=found.job_id,
        assignment_no=found.no,
        run_id=found.run_id,
        requester_id=found.requester_id,
        launch_id=launch_id,
        cli_version=found.cli_version,
        profile_id=found.profile_id,
        provider=str(spec['provider']),
        requested_model=found.requested_model,
    )


async def _settle_changes(
    db: AsyncSession,
    found: Any,
    owner_id: UUID,
    *,
    now: datetime,
    result: dict[str, object],
) -> tuple[int, Changes, results.Judged | None]:
    pending = await artifacts_crud.pending_count(db, found.job_id, found.no)
    if pending > 0:
        version = await dispatch_crud.bump_run(db, found.run_id)
        return version, Changes(runs=[RunChange(found.project_id, found.run_id, version)]), None
    taken = await results.conclude_files(db, _ran(found), result, now=now)
    await dispatch_crud.close_assignment(db, found.job_id, found.no, now)
    row = await rounds.lock_for_request(db, found.project_id, found.round_id, changes_round=True)
    await rounds.update_round(db, found.project_id, row, owner_id, now)
    changes = Changes(
        rounds=[RoundChange(found.project_id, found.round_id, row.version + 1)],
        runs=[RunChange(found.project_id, found.run_id, taken.run_version)],
    )
    return taken.run_version, changes, taken.judged


async def begin(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    upload_id: str,
    size_bytes: int,
    uploads: EvidenceUploads,
    now: datetime,
) -> Outcome:
    """Open an upload round for a listed place, replacing an unfinished earlier round."""
    found = await _offer(db, owner_id, epoch, key, changes_round=False)
    if found is None:
        return Outcome(error='stale_dispatch')
    phase = await _phase(db, found)
    if phase == 'closed_by_server':
        return Outcome(error='stale_dispatch')
    declared = _declared(cast('dict[str, object]', found.spec))
    if artifact_id not in declared:
        return Outcome(error='artifact_not_declared')
    if phase == 'before_result':
        return Outcome(error='conflict')
    row = await artifacts_crud.artifact(db, found.job_id, found.no, artifact_id, lock=True)
    if row is None:
        return Outcome(error='conflict')
    if row.state in rules.SETTLED or phase == 'closed_by_result':
        return Outcome(error='conflict')
    upload_key: tuple[UUID, int, str] = (found.job_id, found.no, artifact_id)
    if row.state == 'uploading' and row.upload_id == upload_id:
        assert row.upload_round is not None
        if await asyncio.to_thread(uploads.matches, upload_key, round_no=row.upload_round, upload_id=upload_id):
            return Outcome(body=_upload_state(artifact_id, upload_id, 'uploading'))
        return Outcome(error='conflict')
    round_no = (row.upload_round or 0) + 1
    undo_if_rolled_back(db, lambda: _discard_upload_round(uploads, upload_key, round_no, upload_id))
    if not await run_to_completion(
        asyncio.to_thread(
            uploads.begin,
            upload_key,
            round_no=round_no,
            upload_id=upload_id,
            declared=size_bytes,
            now=now,
        )
    ):
        return Outcome(error='unavailable')
    row.state = 'uploading'
    row.upload_id = upload_id
    row.upload_round = round_no
    row.size = size_bytes
    row.reason = None
    await db.flush()
    return Outcome(body=_upload_state(artifact_id, upload_id, 'uploading'))


async def chunk(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    upload_id: str,
    index: int,
    data: bytes,
    uploads: EvidenceUploads,
    now: datetime,
) -> Outcome:
    """Append one chunk in order to the current upload round."""
    found = await _offer(db, owner_id, epoch, key, changes_round=False)
    if found is None:
        return Outcome(error='stale_dispatch')
    phase = await _phase(db, found)
    if phase == 'closed_by_server':
        return Outcome(error='stale_dispatch')
    if phase in ('before_result', 'closed_by_result'):
        return Outcome(error='conflict')
    row = await artifacts_crud.artifact(db, found.job_id, found.no, artifact_id)
    if row is None or row.state != 'uploading' or row.upload_id != upload_id or row.upload_round is None:
        return Outcome(error='conflict')
    if row.state in rules.SETTLED:
        return Outcome(error='conflict')
    upload_key: tuple[UUID, int, str] = (found.job_id, found.no, artifact_id)
    outcome = await run_to_completion(
        asyncio.to_thread(
            uploads.append,
            upload_key,
            round_no=row.upload_round,
            upload_id=upload_id,
            index=index,
            data=data,
            now=now,
        )
    )
    if outcome != 'ok':
        return Outcome(error='conflict')
    return Outcome(body={'artifact_id': artifact_id, 'upload_id': upload_id, 'index': index})


async def status(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    uploads: EvidenceUploads,
) -> Outcome:
    """Report a place's stored upload state."""
    found = await _offer(db, owner_id, epoch, key, changes_round=False)
    if found is None:
        return Outcome(error='stale_dispatch')
    phase = await _phase(db, found)
    if phase == 'closed_by_server':
        return Outcome(error='stale_dispatch')
    declared = _declared(cast('dict[str, object]', found.spec))
    if artifact_id not in declared:
        return Outcome(error='artifact_not_declared')
    if phase == 'before_result':
        return Outcome(body=_upload_state(artifact_id, None, 'declared'))
    row = await artifacts_crud.artifact(db, found.job_id, found.no, artifact_id)
    if row is None:
        return Outcome(body=_upload_state(artifact_id, None, 'missing'))
    if row.state in rules.SETTLED:
        await _discard_temp(
            uploads,
            (found.job_id, found.no, artifact_id),
            round_no=row.upload_round,
            upload_id=row.upload_id,
        )
    return Outcome(body=_upload_state(artifact_id, row.upload_id, row.state))


async def fail(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    reason: str,
    uploads: EvidenceUploads,
    now: datetime,
) -> Outcome:
    """Close a listed place as missing because the PC could not send the file."""
    found = await _offer(db, owner_id, epoch, key, changes_round=True)
    if found is None:
        return Outcome(error='stale_dispatch')
    phase = await _phase(db, found)
    if phase == 'closed_by_server':
        return Outcome(error='stale_dispatch')
    declared = _declared(cast('dict[str, object]', found.spec))
    if artifact_id not in declared:
        return Outcome(error='artifact_not_declared')
    if phase == 'before_result':
        return Outcome(error='conflict')
    row = await artifacts_crud.artifact(db, found.job_id, found.no, artifact_id, lock=True)
    if row is None:
        return Outcome(body=_upload_state(artifact_id, None, 'missing'))
    upload_key: tuple[UUID, int, str] = (found.job_id, found.no, artifact_id)
    if row.state in rules.SETTLED:
        await _discard_temp(uploads, upload_key, round_no=row.upload_round, upload_id=row.upload_id)
        return Outcome(body=_upload_state(artifact_id, row.upload_id, row.state))
    await _discard_temp(uploads, upload_key)
    row.state = 'missing'
    row.size = None
    row.reason = evidence.pc_fail_reason(reason)
    await db.flush()
    _, changes, judged = await _settle_changes(
        db, found, owner_id, now=now, result=cast('dict[str, object]', found.result)
    )
    return Outcome(
        body=_upload_state(artifact_id, row.upload_id, 'missing'),
        changes=changes,
        judged=judged,
        cleanup_temp=True,
    )


async def finish_precheck(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    key: Key,
    *,
    artifact_id: str,
    upload_id: str,
    uploads: EvidenceUploads,
    now: datetime,
) -> FinishPlan | Outcome:
    """Check a finish may run, so the external checks and put happen outside any transaction."""
    found = await artifacts_crud.offer(db, owner_id, epoch, key.job_id, key.attempt_id, key.assignment_no)
    phase = await _phase(db, found) if found is not None else 'before_result'
    declared = _declared(cast('dict[str, object]', found.spec)) if found is not None else {}
    if early := _finish_entry(found, phase, declared, artifact_id):
        return early
    assert found is not None
    row = await artifacts_crud.artifact(db, found.job_id, found.no, artifact_id)
    return await _finish_plan(
        found,
        phase=phase,
        row=row,
        declared=declared,
        key=key,
        artifact_id=artifact_id,
        upload_id=upload_id,
        uploads=uploads,
        now=now,
    )


def _finish_entry(found: Any, phase: rules.SlotPhase, declared: dict[str, str], artifact_id: str) -> Outcome | None:
    if found is None or phase == 'closed_by_server':
        return Outcome(error='stale_dispatch')
    if artifact_id not in declared or phase == 'before_result':
        return Outcome(error='conflict')
    return None


async def _finish_plan(
    found: Any,
    *,
    phase: rules.SlotPhase,
    row: result_model.Artifact | None,
    declared: dict[str, str],
    key: Key,
    artifact_id: str,
    upload_id: str,
    uploads: EvidenceUploads,
    now: datetime,
) -> FinishPlan | Outcome:
    if row is None:
        return Outcome(error='conflict')
    if row.state in rules.SETTLED:
        await _discard_temp(
            uploads,
            (found.job_id, found.no, artifact_id),
            round_no=row.upload_round,
            upload_id=row.upload_id,
        )
        return Outcome(body=_upload_state(artifact_id, row.upload_id, row.state))
    if phase == 'closed_by_result':
        return Outcome(body=_upload_state(artifact_id, row.upload_id, row.state))
    if row.state != 'uploading' or row.upload_id != upload_id or row.upload_round is None or row.size is None:
        return Outcome(error='conflict')
    upload_key: tuple[UUID, int, str] = (found.job_id, found.no, artifact_id)
    if not await asyncio.to_thread(uploads.matches, upload_key, round_no=row.upload_round, upload_id=upload_id):
        return Outcome(error='conflict')
    form = declared[artifact_id].rsplit('.', 1)[-1]
    if form not in ('png', 'txt'):
        return Outcome(error='conflict')
    result = found.result
    if not isinstance(result, dict) or found.launch_id is None:
        return Outcome(error='conflict')
    return FinishPlan(
        key=key,
        ran=_ran(found),
        result=result,
        round_id=found.round_id,
        project_id=found.project_id,
        artifact_id=artifact_id,
        step_id=row.step_id,
        upload_id=upload_id,
        upload_round=row.upload_round,
        declared_size=row.size,
        form=form,
    )


def _judge_file(form: Literal['png', 'txt'], raw: bytes) -> tuple[evidence.FileVerdict, bytes | None]:
    verdict = evidence.classify_file(form, raw)
    digest = hashlib.sha256(raw).digest() if verdict.state == 'registered' else None
    return verdict, digest


async def finish_file(
    plan: FinishPlan,
    *,
    uploads: EvidenceUploads,
    upload_client: S3Client | None,
    bucket: str,
    now: datetime,
) -> FileOutcome | Outcome:
    """Check the received file for its size, form and secrets, and put a registered file's object."""
    upload_key: tuple[UUID, int, str] = (plan.key.job_id, plan.key.assignment_no, plan.artifact_id)
    raw = await asyncio.to_thread(
        uploads.read, upload_key, round_no=plan.upload_round, upload_id=plan.upload_id, now=now
    )
    if raw is None:
        return Outcome(error='conflict')
    if evidence.check_size(plan.declared_size, len(raw)) == 'conflict':
        await asyncio.to_thread(uploads.discard, upload_key, round_no=plan.upload_round, upload_id=plan.upload_id)
        return Outcome(error='conflict')
    verdict, digest = await asyncio.to_thread(_judge_file, plan.form, raw)
    if verdict.state != 'registered':
        return FileOutcome(state=verdict.state, reason=verdict.reason)
    evidence_id = uuid4()
    object_key = f'evidence/{plan.ran.run_id}/{evidence_id}'
    if upload_client is None:
        return Outcome(error='unavailable')
    try:
        await asyncio.to_thread(storage.put_object, upload_client, bucket, object_key, raw)
    except Exception:
        try:
            await asyncio.to_thread(storage.delete_object, upload_client, bucket, object_key)
        except Exception as exc:
            log.warning('Could not remove an unreferenced evidence object ({})', type(exc).__name__)
        return Outcome(error='unavailable')
    return FileOutcome(
        state='registered',
        bytes=len(raw),
        sha256=digest,
        evidence_id=evidence_id,
        object_key=object_key,
    )


async def finish_register(
    db: AsyncSession,
    owner_id: UUID,
    epoch: int,
    plan: FinishPlan,
    file: FileOutcome,
    *,
    now: datetime,
) -> Outcome:
    """Register a checked file under the round lock, concluding the run when its last file is in."""
    await rounds_crud.lock_round(db, plan.project_id, plan.round_id, key_share=True)
    found = await artifacts_crud.offer(
        db, owner_id, epoch, plan.key.job_id, plan.key.attempt_id, plan.key.assignment_no
    )
    has_object = file.object_key is not None
    if found is None:
        return Outcome(error='stale_dispatch', delete_object=has_object, cleanup_temp=True)
    phase = await _phase(db, found)
    if phase == 'closed_by_server':
        return Outcome(error='stale_dispatch', delete_object=has_object, cleanup_temp=True)
    row = await artifacts_crud.artifact(db, plan.ran.job_id, plan.ran.assignment_no, plan.artifact_id, lock=True)
    if row is None:
        return Outcome(error='conflict', delete_object=has_object, cleanup_temp=True)
    if row.state in rules.SETTLED:
        return Outcome(
            body=_upload_state(plan.artifact_id, row.upload_id, row.state),
            delete_object=has_object,
            cleanup_temp=True,
        )
    if row.state != 'uploading' or row.upload_id != plan.upload_id or row.upload_round != plan.upload_round:
        return Outcome(error='conflict', delete_object=has_object, cleanup_temp=True)
    assert file.state is not None
    if file.state == 'registered':
        assert file.bytes is not None and file.sha256 is not None and file.evidence_id is not None
        assert file.object_key is not None
        row.state = 'registered'
        row.size = file.bytes
        row.reason = None
        await db.flush()
        await artifacts_crud.insert_evidence(
            db,
            result_model.Evidence(
                id=file.evidence_id,
                run_id=plan.ran.run_id,
                step_id=plan.step_id,
                artifact_id=plan.artifact_id,
                object_key=file.object_key,
                bytes=file.bytes,
                sha256=file.sha256,
                registered_at=now,
            ),
        )
    else:
        row.state = file.state
        row.size = None
        row.reason = file.reason
        await db.flush()
    _, changes, judged = await _settle_changes(db, found, owner_id, now=now, result=plan.result)
    return Outcome(
        body=_upload_state(plan.artifact_id, plan.upload_id, file.state),
        changes=changes,
        judged=judged,
        cleanup_temp=True,
    )


async def finish_lookup(db: AsyncSession, plan: FinishPlan, file: FileOutcome) -> Outcome:
    """After an unknown commit outcome, lock the artifact row and find whether our evidence committed."""
    await artifacts_crud.set_lock_timeout_ms(db, EVIDENCE_LOOKUP_LOCK_TIMEOUT_MS)
    row = await artifacts_crud.artifact(db, plan.ran.job_id, plan.ran.assignment_no, plan.artifact_id, lock=True)
    if file.state == 'registered':
        assert file.evidence_id is not None and file.object_key is not None
        key = await artifacts_crud.evidence_key(db, file.evidence_id)
        if key == file.object_key:
            upload_id = row.upload_id if row is not None else plan.upload_id
            return Outcome(
                body=_upload_state(plan.artifact_id, upload_id, 'registered'),
                cleanup_temp=True,
            )
        if row is not None and row.state in rules.SETTLED:
            return Outcome(
                body=_upload_state(plan.artifact_id, row.upload_id, row.state),
                delete_object=True,
                cleanup_temp=True,
            )
        return Outcome(error='unavailable', delete_object=True)
    if row is not None and row.state == file.state:
        return Outcome(
            body=_upload_state(plan.artifact_id, row.upload_id, row.state),
            cleanup_temp=True,
        )
    if row is not None and row.state in rules.SETTLED:
        return Outcome(
            body=_upload_state(plan.artifact_id, row.upload_id, row.state),
            cleanup_temp=True,
        )
    return Outcome(error='unavailable')


async def evidence_original(db: AsyncSession, run_id: UUID, evidence_id: UUID) -> EvidenceOriginal | None:
    """The stored original a run lists, or nothing when this run has no such registered file."""
    row = await artifacts_crud.evidence_original(db, run_id, evidence_id)
    if row is None:
        return None
    paths = _declared(cast('dict[str, object]', row.spec))
    path = paths[str(row.artifact_id)]
    name = path.rsplit('/', 1)[-1]
    form = cast('evidence.FileForm', path.rsplit('.', 1)[-1])
    return EvidenceOriginal(
        project_id=row.project_id,
        object_key=row.object_key,
        size=row.bytes,
        sha256=row.sha256,
        name=name,
        media_type=evidence.MEDIA_TYPES[form],
        content_type=evidence.CONTENT_TYPES[form],
    )
