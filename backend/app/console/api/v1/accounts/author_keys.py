from fastapi import APIRouter

from backend.app.console.api.authorized_writes import AuthorKeyWrite, IssueAuthorKeyWrite
from backend.app.console.api.responses import console_errors
from backend.app.console.schema.author_keys import Issued, KeyStatus
from backend.app.console.service import author_keys
from backend.app.user.security.session import CurrentActor, RequireOrigin
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(prefix='/me/author-key')


@router.get('', responses=console_errors(401, 403, 409, 503))
async def read_author_key(actor: CurrentActor, db: CurrentReadSession) -> KeyStatus | None:
    return await author_keys.read_status(db, actor.account.id)


@router.post('', status_code=201, dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 503))
async def issue_author_key(
    command: IssueAuthorKeyWrite, sessions: CurrentSessionFactory, event_id: RequestId
) -> Issued:
    return await author_keys.issue(command.actor.identity, sessions, event_id)


@router.put('', dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 422, 503))
async def rotate_author_key(command: AuthorKeyWrite, sessions: CurrentSessionFactory, event_id: RequestId) -> Issued:
    return await author_keys.rotate(command.actor.identity, sessions, command.body.key_id, event_id)


@router.delete('', status_code=204, dependencies=[RequireOrigin], responses=console_errors(401, 403, 409, 422, 503))
async def revoke_author_key(command: AuthorKeyWrite, sessions: CurrentSessionFactory, event_id: RequestId) -> None:
    await author_keys.revoke(command.actor.identity, sessions, command.body.key_id, event_id)
