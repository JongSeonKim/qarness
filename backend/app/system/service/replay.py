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


@dataclass(frozen=True)
class Item:
    """One item of a batch request; ``result`` holds its state and what that state carries."""

    item_id: UUID
    item_key: UUID
    tc_id: UUID
    result: dict[str, object]


@dataclass(frozen=True)
class NewItem:
    item_id: UUID
    item_key: UUID
    tc_id: UUID
    body: dict[str, object]


def _item(row: system_model.RequestItem) -> Item:
    return Item(row.id, row.item_key, row.tc_id, row.result)


async def item_keys_used(db: AsyncSession, request: Request, item_keys: list[UUID]) -> bool:
    """Whether another request of the same person to the same operation already named one of these items."""
    return await replay_crud.item_keys_used(db, request.owner_id, request.operation, item_keys)


async def record_items(db: AsyncSession, request: Request, items: list[NewItem]) -> None:
    """List every item as pending, in request order, once the request itself is saved."""
    await db.flush()
    await replay_crud.insert_items(
        db,
        [
            system_model.RequestItem(
                id=item.item_id,
                owner_id=request.owner_id,
                operation=request.operation,
                key_digest=request.key_digest,
                item_key=item.item_key,
                tc_id=item.tc_id,
                position=position,
                hash=replay.body_digest(item.body),
                result={'state': 'pending'},
            )
            for position, item in enumerate(items)
        ],
    )


async def read_items(db: AsyncSession, request: Request) -> list[Item]:
    rows = await replay_crud.items(db, request.owner_id, request.operation, request.key_digest)
    return [_item(row) for row in rows]


async def read_item(db: AsyncSession, item_id: UUID) -> Item:
    return _item(await replay_crud.read_item(db, item_id))


async def finish_item(db: AsyncSession, item_id: UUID, result: dict[str, object]) -> None:
    (await replay_crud.read_item(db, item_id)).result = result
    await db.flush()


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
