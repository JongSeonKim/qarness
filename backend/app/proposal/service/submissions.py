from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError

from backend.app.catalog.service import definitions, projects, test_cases, tools
from backend.app.proposal import model as proposal_model
from backend.app.proposal.crud import proposals as proposals_crud
from backend.app.proposal.domain import replay
from backend.app.proposal.schema import submission
from backend.app.user.service import author_access
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import begin_read_snapshot, request_transaction

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

_OPERATION = 'proposal_submit'


async def submit(
    factory: SessionFactory,
    actor: author_access.AuthorActor,
    payload: dict[str, object],
    idempotency_key: str | None,
    *,
    now: datetime,
) -> UUID:
    command = submission.parse(payload)
    if idempotency_key is None or not idempotency_key.strip():
        raise ContractFailureError('INVALID_PAYLOAD')
    key_digest = replay.key_digest(idempotency_key)
    body_digest = replay.body_digest(payload)

    async with request_transaction(factory) as db:
        await begin_read_snapshot(db)
        scope = await author_access.project_scope(db, actor, write=True)
        await _require_project(db, command.project_id, scope, lock=False)

    async with request_transaction(factory) as db:
        actor = await author_access.recheck_key(db, actor.identity)
        scope = await author_access.project_scope(db, actor, write=True)
        await _require_project(db, command.project_id, scope, lock=False)
        receipt = await proposals_crud.find_replay(db, actor.identity.owner_id, _OPERATION, key_digest)
        if receipt is not None:
            if receipt.body_digest != body_digest:
                raise ContractFailureError('REQUEST_CHANGED')
            return receipt.proposal_id

        if command.entity == 'tc' and command.operation == 'update':
            await proposals_crud.lock_attachment_candidates(db, command.project_id)
        await _require_project(db, command.project_id, scope, lock=True)
        replacement, target_key = await _validate_replacement(db, command)
        proposal = proposal_model.Proposal(
            id=uuid4(),
            project_id=command.project_id,
            proposal_key=await proposals_crud.next_proposal_key(db, command.project_id),
            author_id=actor.identity.account_id,
            submitter_kind='author_agent',
            origin_round_id=None,
            entity=command.entity,
            operation=command.operation,
            target_id=command.target_id,
            target_key=target_key,
            base_revision=command.base_revision,
            replacement=replacement,
            reason=command.reason,
            submitted_at=now,
            state='pending',
        )
        await proposals_crud.insert_submission(
            db,
            proposal,
            proposal_model.RequestReplay(
                owner_id=actor.identity.owner_id,
                operation=_OPERATION,
                key_digest=key_digest,
                body_digest=body_digest,
                proposal_id=proposal.id,
            ),
        )
        return proposal.id


async def _require_project(db: AsyncSession, project_id: UUID, scope: list[UUID] | None, *, lock: bool) -> None:
    if await projects.read_project(db, project_id, scope, lock=lock) is None:
        raise ContractFailureError('NOT_FOUND')


async def _validate_replacement(
    db: AsyncSession, command: submission.Submission
) -> tuple[dict[str, object], str | None]:
    try:
        if command.entity == 'tc':
            return await _validate_case(db, command)
        content, replacement = definitions.parse_tool_replacement(command.replacement)
    except ValidationError:
        raise ContractFailureError('INVALID_PAYLOAD') from None

    if command.target_id is None:
        return replacement, None
    current = await tools.read_tool(db, command.project_id, command.target_id)
    current = _require_current(current, command.base_revision)
    if content == current.content:
        raise ContractFailureError('INVALID_PAYLOAD')
    return replacement, current.key


async def _validate_case(db: AsyncSession, command: submission.Submission) -> tuple[dict[str, object], str | None]:
    content, replacement = definitions.parse_case_replacement(command.replacement, new=command.operation == 'create')
    try:
        await test_cases.validate_case_tools(db, command.project_id, content.tool_ids)
    except test_cases.ToolReferenceMissingError:
        raise ContractFailureError('NOT_FOUND') from None
    if command.target_id is None:
        content = await test_cases.resolve_category(db, command.project_id, content)
        return replacement | {'category': content.category}, None
    current = await test_cases.read_case(db, command.project_id, command.target_id)
    current = _require_current(current, command.base_revision)
    if 'category' in replacement:
        content = await test_cases.resolve_category(db, command.project_id, content)
    else:
        content = replace(content, category=current.content.category)
    replacement['category'] = content.category
    known = {step.step_no for step in current.content.steps}
    supplied = [step.step_no for step in content.steps if step.step_no is not None]
    if content == current.content or len(supplied) != len(set(supplied)) or not known.issuperset(supplied):
        raise ContractFailureError('INVALID_PAYLOAD')
    return replacement, current.key


def _require_current[T: (test_cases.CaseView, tools.ToolView)](current: T | None, base_revision: int | None) -> T:
    if current is None:
        raise ContractFailureError('NOT_FOUND')
    if current.revision != base_revision:
        raise ContractFailureError('STALE_REVISION')
    return current
