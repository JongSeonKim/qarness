import re

from hashlib import sha256
from typing import TYPE_CHECKING

from backend.app.user.crud import accounts as accounts_crud
from backend.app.user.crud import author_keys as author_keys_crud
from backend.app.user.domain.author_keys import AUTHOR_KEY_PREFIX, AUTHOR_KEY_RANDOM_LENGTH
from backend.app.user.domain.author_keys import AuthorActor as AuthorActor
from backend.app.user.domain.author_keys import AuthorIdentity as AuthorIdentity
from backend.app.user.domain.generated_secrets import GENERATION_ALPHABET
from backend.app.user.service import sessions
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession

_KEY_PATTERN = re.compile(rf'{AUTHOR_KEY_PREFIX}[{re.escape(GENERATION_ALPHABET)}]{{{AUTHOR_KEY_RANDOM_LENGTH}}}')


async def authenticate(db: AsyncSession, token: str | None) -> AuthorActor:
    if not token:
        raise ContractFailureError('INVALID_CREDENTIALS')
    if not token.startswith(AUTHOR_KEY_PREFIX):
        raise ContractFailureError('FORBIDDEN')
    if not _KEY_PATTERN.fullmatch(token):
        raise ContractFailureError('INVALID_CREDENTIALS')
    row = await author_keys_crud.find_key_identity(db, digest=sha256(token.encode('ascii')).digest())
    if row is None:
        raise ContractFailureError('INVALID_CREDENTIALS')
    owner_id, account_id, key_id, role = row
    return AuthorActor(AuthorIdentity(owner_id, account_id, key_id), role)


async def recheck_key(db: AsyncSession, identity: AuthorIdentity, *, lock: bool = True) -> AuthorActor:
    if lock:
        await accounts_crud.lock_accounts(db, [identity.owner_id])
        account = await author_keys_crud.personal_account(db, identity.owner_id, lock=True)
        if account is None or account.id != identity.account_id:
            raise ContractFailureError('INVALID_CREDENTIALS')
    row = await author_keys_crud.find_key_identity(db, key_id=identity.key_id)
    if row is None or row[:3] != (identity.owner_id, identity.account_id, identity.key_id):
        raise ContractFailureError('INVALID_CREDENTIALS')
    return AuthorActor(identity, row[3])


async def project_scope(db: AsyncSession, actor: AuthorActor, *, write: bool = False) -> list[UUID] | None:
    needed = 'console.qa.write' if write else 'console.qa.read'
    if needed not in await sessions.account_permissions(db, actor.identity.owner_id, actor.role):
        raise ContractFailureError('FORBIDDEN')
    return await sessions.account_project_scope(db, actor.identity.owner_id, actor.role)
