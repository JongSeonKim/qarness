import pytest

from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table, select
from sqlalchemy.dialects import postgresql

from backend.database.query import for_no_key_update

pytestmark = pytest.mark.unit


def test_write_row_locks_use_no_key_update() -> None:
    """Use PostgreSQL's weaker writer lock and limit it to the requested table in a join."""
    metadata = MetaData()
    parent = Table('parent', metadata, Column('id', Integer, primary_key=True))
    child = Table('child', metadata, Column('parent_id', ForeignKey('parent.id')))
    dialect = postgresql.dialect()

    single = for_no_key_update(select(child))
    joined = for_no_key_update(select(child).join(parent), of=child)

    assert str(single.compile(dialect=dialect)).endswith('FOR NO KEY UPDATE')
    assert str(joined.compile(dialect=dialect)).endswith('FOR NO KEY UPDATE OF child')
    assert joined.get_execution_options()['populate_existing'] is True
