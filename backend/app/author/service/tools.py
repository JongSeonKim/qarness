from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import ValidationError

from backend.app.author.schema import tools as schema
from backend.app.catalog.service import categories, definitions, projects, test_cases, tools
from backend.app.guide.service import guides
from backend.app.proposal.service import submissions
from backend.app.user.service import author_access
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import begin_read_snapshot, request_transaction

if TYPE_CHECKING:
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory

_READ_TOOLS = frozenset({
    'guide_get',
    'project_list',
    'project_get',
    'tool_list',
    'tool_get',
    'tc_list',
    'tc_get',
    'tc_category_list',
})


async def dispatch(
    tool: str,
    payload: dict[str, object],
    actor: author_access.AuthorActor,
    factory: SessionFactory,
    idempotency_key: str | None,
) -> schema.ToolResult:
    if tool == 'proposal_submit':
        return build_result(
            schema.Pending,
            proposal_id=await submissions.submit(factory, actor, payload, idempotency_key, now=datetime.now(UTC)),
        )
    if tool not in _READ_TOOLS:
        raise ContractFailureError('FORBIDDEN')
    async with request_transaction(factory) as db:
        await begin_read_snapshot(db)
        fresh_actor = await author_access.recheck_key(db, actor.identity, lock=False)
        if tool == 'guide_get':
            parse_arguments(schema.GuideArgs, payload)
            guide = await guides.latest_guide(db, 'author')
            if guide is None:
                raise ContractFailureError('UNAVAILABLE')
            revision, body = guide
            return build_result(schema.Guide, revision=revision, body=body)
        scope = await author_access.project_scope(db, fresh_actor)
        if tool == 'project_list':
            args = parse_arguments(schema.Page, payload)
            rows = await projects.page_projects(db, scope, _after(args.cursor), args.size + 1)
            return page_result(
                schema.Results[schema.ProjectResult],
                [build_result(schema.ProjectResult, id=id_, project_key=key, name=name) for id_, key, name in rows],
                args.size,
            )
        return await _project_tool(db, tool, payload, scope)


async def _project_tool(
    db: AsyncSession, tool: str, payload: dict[str, object], scope: list[UUID] | None
) -> (
    schema.ProjectResult | schema.Definition | schema.Results[schema.Definition] | schema.Results[schema.CategoryResult]
):
    if tool == 'project_get':
        args = parse_arguments(schema.Project, payload)
        project = await _project(db, args.project_id, scope)
        return build_result(schema.ProjectResult, id=project.id, project_key=project.key, name=project.name)
    if tool in ('tool_list', 'tc_list', 'tc_category_list'):
        page = parse_arguments(schema.ProjectPage, payload)
        await _project(db, page.project_id, scope)
        after = _after(page.cursor)
        if tool == 'tc_category_list':
            refs = await categories.page_categories(db, page.project_id, after, page.size + 1)
            return page_result(
                schema.Results[schema.CategoryResult],
                [build_result(schema.CategoryResult, id=ref.id, name=ref.name) for ref in refs],
                page.size,
            )
        if tool == 'tc_list':
            cases = await test_cases.page_cases(db, page.project_id, after, page.size + 1)
            return page_result(
                schema.Results[schema.Definition], [_case(item, page.project_id) for item in cases], page.size
            )
        rows = await tools.page_tools(db, page.project_id, after, page.size + 1)
        return page_result(
            schema.Results[schema.Definition], [_tool(item, page.project_id) for item in rows], page.size
        )
    asset = parse_arguments(schema.Asset, payload)
    await _project(db, asset.project_id, scope)
    if tool == 'tc_get':
        item = await test_cases.read_case(db, asset.project_id, asset.id)
        if item is not None:
            return _case(item, asset.project_id)
    else:
        definition = await tools.read_tool(db, asset.project_id, asset.id)
        if definition is not None:
            return _tool(definition, asset.project_id)
    raise ContractFailureError('NOT_FOUND')


async def _project(db: AsyncSession, project_id: UUID, scope: list[UUID] | None) -> projects.ProjectRecord:
    project = await projects.read_project(db, project_id, scope, lock=False)
    if project is None:
        raise ContractFailureError('NOT_FOUND')
    return project


def _after(cursor: str) -> UUID | None:
    return UUID(cursor) if cursor else None


def _case(case: test_cases.CaseView, project_id: UUID) -> schema.Definition:
    return build_result(
        schema.Definition,
        entity='tc',
        id=case.id,
        project_id=project_id,
        key=case.key,
        revision=case.revision,
        body=definitions.case_body(case),
    )


def _tool(tool: tools.ToolView, project_id: UUID) -> schema.Definition:
    return build_result(
        schema.Definition,
        entity='tool',
        id=tool.id,
        project_id=project_id,
        key=tool.key,
        revision=tool.revision,
        body=definitions.tool_body(tool),
    )


def parse_arguments[T: schema.AuthorModel](model: type[T], payload: dict[str, object]) -> T:
    try:
        return model.model_validate(payload)
    except ValidationError:
        raise ContractFailureError('INVALID_PAYLOAD') from None


def build_result[T: schema.AuthorModel](model: type[T], **fields: object) -> T:
    try:
        return model.model_validate(fields, strict=True)
    except ValidationError:
        raise ContractFailureError('INTERNAL') from None


def page_result[T: (schema.ProjectResult, schema.CategoryResult, schema.Definition)](
    model: type[schema.Results[T]], rows: list[T], size: int
) -> schema.Results[T]:
    cursor = rows[size - 1].id if len(rows) > size else None
    return build_result(model, items=rows[:size], next_cursor=cursor)
