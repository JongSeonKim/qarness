from typing import Annotated

from fastapi import APIRouter, Body, Depends, Header

from backend.app.author.schema.tools import ToolResult
from backend.app.author.service import tools
from backend.app.user.security.author import CurrentAuthor
from backend.common.exception.contract_failure import ContractFailureError
from backend.common.response.contract_error import ContractError
from backend.database.db import CurrentSessionFactory
from backend.middleware.body_limit_middleware import RequestBodyLimit
from backend.utils.serializers import MsgSpecJSONResponse

router = APIRouter(prefix='/tools')


@router.post(
    '/{tool}',
    dependencies=[Depends(RequestBodyLimit(1024 * 1024))],
    response_model=ToolResult,
    responses={status: {'model': ContractError} for status in (401, 403, 404, 409, 413, 422, 500, 503)},
)
async def run_author_tool(
    tool: str,
    payload: Annotated[dict[str, object], Body()],
    actor: CurrentAuthor,
    factory: CurrentSessionFactory,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> MsgSpecJSONResponse:
    result = await tools.dispatch(tool, payload, actor, factory, idempotency_key)
    try:
        return MsgSpecJSONResponse(result.model_dump(mode='json', warnings='error'))
    except Exception:
        raise ContractFailureError('INTERNAL') from None
