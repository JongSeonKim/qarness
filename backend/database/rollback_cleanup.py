"""Remove an uploaded S3 object when its database transaction rolls back.

The session owner commits after the evidence service returns. A rollback or session close runs the
registered cleanup. If the commit outcome is unknown, the owner calls ``keep_side_effects`` because
a committed evidence row may reference the object.
"""

from typing import TYPE_CHECKING

from fastapi.concurrency import run_in_threadpool
from loguru import logger as log
from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.util.concurrency import await_only

from backend.utils.concurrency import run_to_completion

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import SessionTransaction

_PENDING = 'undo_if_rolled_back'


def undo_if_rolled_back(db: AsyncSession, undo: Callable[[], None]) -> None:
    """Call ``undo`` once the session's current outermost transaction ends without its writes.

    It is not called when the transaction commits, nor when its owner keeps the side effects of a commit whose
    outcome is unknown. The callback runs in a worker thread and must not touch the session. An error it raises
    is logged and does not replace the error that ended the transaction.
    """
    session = db.sync_session
    root = session.get_transaction()
    if root is None:
        msg = 'undo_if_rolled_back needs an open transaction'
        raise RuntimeError(msg)
    session.info.setdefault(_PENDING, []).append((root, undo))


def keep_side_effects(db: AsyncSession, *, reason: str) -> None:
    """Keep the side effects registered for the session's current outermost transaction instead of undoing them.

    For a commit that failed without telling whether the database applied it. ``reason`` is logged with the
    count kept, so it must not carry values from the request.
    """
    session = db.sync_session
    root = session.get_transaction()
    pending = session.info.get(_PENDING) or []
    if root is None or not (kept := [entry for entry in pending if entry[0] is root]):
        return
    session.info[_PENDING] = [entry for entry in pending if entry[0] is not root]
    log.warning('Commit outcome unknown ({}); keeping {} side effect(s) instead of undoing them', reason, len(kept))


@event.listens_for(Session, 'after_commit')
def _forget_after_commit(session: Session) -> None:
    # A savepoint's commit fires this too; only the outermost one makes the writes durable.
    if session.get_nested_transaction() is not None:
        return
    root = session.get_transaction()
    if pending := session.info.get(_PENDING):
        session.info[_PENDING] = [(transaction, undo) for transaction, undo in pending if transaction is not root]


@event.listens_for(Session, 'after_transaction_end')
def _undo_after_rollback(session: Session, transaction: SessionTransaction) -> None:
    if transaction.parent is not None:
        return
    pending = session.info.pop(_PENDING, [])
    for ended, undo in pending:
        if ended is transaction:
            try:
                # AsyncSession invokes events inside SQLAlchemy's greenlet. Yield to the event
                # loop while the worker deletes the object, including on an explicit session close.
                await_only(run_to_completion(run_in_threadpool(undo)))
            except Exception as exc:
                log.warning('Could not remove unreferenced object ({})', type(exc).__name__)
