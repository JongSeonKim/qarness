from dataclasses import dataclass
from typing import TYPE_CHECKING

from backend.app.system import model as system_model
from backend.app.system.crud import replay as replay_crud
from backend.app.system.domain import replay
from backend.app.system.service import instance
from backend.common.exception.contract_failure import ContractFailureError

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


@dataclass(frozen=True)
class Request:
    owner_id: UUID
    operation: str
    key_digest: bytes
    body_digest: bytes

    @classmethod
    def proposal(cls, owner: UUID, operation: str, key: str, body: dict[str, object]) -> Request:
        return cls(owner, operation, replay.key_digest(key), replay.body_digest(body))


@dataclass(frozen=True)
class RoundResult:
    request: Request
    round_id: UUID
    result: dict[str, object]


async def round_key(db: AsyncSession, key: str) -> bytes:
    installation = await instance.read_instance_id(db)
    if installation is None:
        raise ContractFailureError('UNAVAILABLE')
    return replay.key_digest(f'{installation}:{key}')


def round_request(owner: UUID, operation: str, digest: bytes, body: dict[str, object]) -> Request:
    return Request(owner, operation, digest, replay.body_digest(body))


async def find_round(db: AsyncSession, owner: UUID, digest: bytes) -> RoundResult | None:
    row = await replay_crud.round_result(db, owner, digest)
    if row is None:
        return None
    assert row.round_id and row.result is not None
    return RoundResult(Request(owner, row.operation, digest, row.body_digest), row.round_id, row.result)


def settings_request(owner: UUID, operation: str, key: str, body: dict[str, object]) -> Request:
    return Request(owner, operation, replay.key_digest(key), replay.body_digest(body))


async def find_settings(db: AsyncSession, request: Request) -> dict[str, object] | None:
    """The first answer to a settings write with this key, if the key was used for the same request."""
    row = await replay_crud.keyed_result(db, request.owner_id, request.key_digest)
    if row is None:
        return None
    if (row.operation, row.body_digest) != (request.operation, request.body_digest):
        raise ContractFailureError('REQUEST_CHANGED')
    assert row.result is not None
    return row.result


async def find_proposal(db: AsyncSession, request: Request) -> UUID | None:
    row = await replay_crud.proposal(db, request.owner_id, request.operation, request.key_digest)
    if row is None:
        return None
    if request.body_digest != row.body_digest:
        raise ContractFailureError('REQUEST_CHANGED')
    return row.proposal_id


def save(
    db: AsyncSession,
    request: Request,
    *,
    proposal_id: UUID | None = None,
    round_id: UUID | None = None,
    result: dict[str, object] | None = None,
) -> None:
    replay_crud.save(
        db,
        system_model.RequestReplay(
            owner_id=request.owner_id,
            operation=request.operation,
            key_digest=request.key_digest,
            body_digest=request.body_digest,
            proposal_id=proposal_id,
            round_id=round_id,
            result=result,
        ),
    )
