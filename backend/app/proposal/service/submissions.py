from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError

from backend.app.catalog.service import categories, definitions, projects, test_cases, tools
from backend.app.proposal import model as proposal_model
from backend.app.proposal.crud import proposals as proposals_crud
from backend.app.proposal.schema import submission
from backend.app.system.service import replay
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
    request = replay.Request.proposal(actor.identity.owner_id, _OPERATION, idempotency_key, payload)

    async with request_transaction(factory) as db:
        await begin_read_snapshot(db)
        scope = await author_access.project_scope(db, actor, write=True)
        await _require_project(db, command.project_id, scope, lock=False)

    async with request_transaction(factory) as db:
        actor = await author_access.recheck_key(db, actor.identity)
        scope = await author_access.project_scope(db, actor, write=True)
        await _require_project(db, command.project_id, scope, lock=False)
        previous = await replay.find_proposal(db, request)
        if previous is not None:
            return previous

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
        await proposals_crud.insert_submission(db, proposal)
        replay.save(db, request, proposal_id=proposal.id)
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
    current = None
    if command.target_id is not None:
        current = await test_cases.read_case(db, command.project_id, command.target_id)
        current = _require_current(current, command.base_revision)
        if definitions.keeps_categories(command.replacement):
            content = replace(content, category_ids=current.content.category_ids)
    try:
        refs = await categories.require_active(db, command.project_id, content.category_ids)
    except categories.CategoryNotFoundError:
        raise ContractFailureError('NOT_FOUND') from None
    except categories.CategoryDeletedError:
        raise ContractFailureError('CATEGORY_DELETED') from None
    replacement |= definitions.category_fields(refs)
    if current is None:
        return replacement, None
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
