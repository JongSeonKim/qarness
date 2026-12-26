# Raw SQL writes lack the table metadata used here, so callers cannot rely on them to wake listeners.

from typing import TYPE_CHECKING

from loguru import logger as log
from sqlalchemy import Table, event
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import ORMExecuteState, SessionTransaction, UOWTransaction

type Listener = Callable[[frozenset[str]], None]

_WRITTEN = 'commit_watch_tables'
_listeners: set[Listener] = set()


def watch(listener: Listener) -> Callable[[], None]:
    # Listeners run inside the commit and must neither block nor start database work.
    _listeners.add(listener)

    def stop() -> None:
        _listeners.discard(listener)

    return stop


def _note(session: Session, *tables: str) -> None:
    session.info.setdefault(_WRITTEN, set()).update(tables)


@event.listens_for(Session, 'after_flush')
def _note_flushed(session: Session, _context: UOWTransaction) -> None:
    changed = (*session.new, *session.deleted, *(item for item in session.dirty if session.is_modified(item)))
    _note(session, *(item.__table__.name for item in changed))


@event.listens_for(Session, 'do_orm_execute')
def _note_executed(state: ORMExecuteState) -> None:
    if not (state.is_insert or state.is_update or state.is_delete):
        return
    table = getattr(state.statement, 'table', None)
    if isinstance(table, Table):
        _note(state.session, table.name)


@event.listens_for(Session, 'after_commit')
def _report_committed(session: Session) -> None:
    # A savepoint's commit fires this too; only the outermost one makes the writes durable.
    if session.get_nested_transaction() is not None:
        return
    if written := session.info.pop(_WRITTEN, None):
        for listener in tuple(_listeners):
            try:
                listener(frozenset(written))
            except Exception as exc:
                log.warning('A commit listener failed ({})', type(exc).__name__)


@event.listens_for(Session, 'after_transaction_end')
def _forget_uncommitted(session: Session, transaction: SessionTransaction) -> None:
    if transaction.parent is None:
        session.info.pop(_WRITTEN, None)
