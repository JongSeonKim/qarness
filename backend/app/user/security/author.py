from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.user.service import author_access
from backend.database.db import CurrentSessionFactory, request_transaction

_bearer = HTTPBearer(auto_error=False, scheme_name='AuthorKey')


async def _author_actor(
    factory: CurrentSessionFactory,
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> author_access.AuthorActor:
    async with request_transaction(factory) as db:
        return await author_access.authenticate(db, authorization.credentials if authorization else None)


CurrentAuthor = Annotated[author_access.AuthorActor, Depends(_author_actor)]
