from typing import Annotated

from fastapi import APIRouter, Depends, Request

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.author_keys import CurrentKey, Issued, KeyStatus
from backend.app.console.service import author_keys
from backend.app.user.security.session import Principal, RequireOrigin, requires, requires_read
from backend.common.exception.contract_failure import ContractFailureError
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(prefix='/me/author-key')


async def _refuse_body(request: Request) -> None:
    if await request.body():
        raise ContractFailureError('FORBIDDEN')


@router.get('', responses=console_errors(401, 403, 409, 503))
async def read_author_key(
    actor: Annotated[Principal, Depends(requires_read())], db: CurrentReadSession
) -> KeyStatus | None:
    return await author_keys.read_status(db, actor.account.id)


@router.post('', status_code=201, dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 503))
async def issue_author_key(
    actor: Annotated[Principal, Depends(requires())],
    _no_body: Annotated[None, Depends(_refuse_body)],
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> Issued:
    return await author_keys.issue(actor.identity, sessions, event_id)


@router.put('', dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 422, 503))
async def rotate_author_key(
    actor: Annotated[Principal, Depends(requires())],
    body: CurrentKey,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> Issued:
    return await author_keys.rotate(actor.identity, sessions, body.key_id, event_id)


@router.delete('', status_code=204, dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 422, 503))
async def revoke_author_key(
    actor: Annotated[Principal, Depends(requires())],
    body: CurrentKey,
    sessions: CurrentSessionFactory,
    event_id: RequestId,
) -> None:
    await author_keys.revoke(actor.identity, sessions, body.key_id, event_id)
