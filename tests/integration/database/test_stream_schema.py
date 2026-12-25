from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
import yaml

from sqlalchemy.exc import IntegrityError

from backend.app.catalog.service import projects
from backend.app.console.model.changes import Change, StreamHead
from backend.app.console.model.inbox import InboxItem
from backend.app.user.service import add_human
from tests.support.console_execution import app, person, project, queued_world

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tests.support.daemon_person import Person

__all__ = ['app', 'person', 'project']
pytestmark = pytest.mark.integration

_INBOX_ROWS = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/inbox_rows.yaml').read_text(encoding='utf-8')
)['inbox_rows']


@pytest.mark.parametrize(
    ('kind', 'impact', 'refused'),
    [
        ('workload.changed', 'summary', None),
        ('workload.changed', 'detail', None),
        ('inbox.changed', None, None),
        ('workload.changed', None, 'ck_change_impact_kind'),
        ('workload.changed', 'other', 'ck_change_impact'),
        ('inbox.changed', 'summary', 'ck_change_impact_kind'),
    ],
)
async def test_only_a_work_change_has_an_impact(
    isolated_db: async_sessionmaker[AsyncSession], kind: str, impact: str | None, refused: str | None
) -> None:
    """The impact column is filled for a work change and no other."""
    key = uuid4()
    async with isolated_db.begin() as db:
        db.add(StreamHead(scope='self', id=key, seq=1))

    async def write() -> None:
        async with isolated_db.begin() as db:
            db.add(
                Change(
                    scope='self',
                    id=key,
                    seq=1,
                    type=kind,
                    entity_id=key,
                    version=1,
                    impact=impact,
                    at=datetime.now(UTC),
                )
            )

    if refused is None:
        await write()
    else:
        with pytest.raises(IntegrityError, match=refused):
            await write()


async def test_an_inbox_item_has_the_columns_of_its_kind(
    person: Person, project: UUID, isolated_db: async_sessionmaker[AsyncSession]
) -> None:
    """Only a notice names its round and run itself, and the grade follows the kind."""
    world = await queued_world(person, project)
    ((run_id, _, _),) = await world.runs()
    async with isolated_db.begin() as db:
        other = (await projects.create_project(db, key='ZZ', name='Other')).id

    async def store(project_id: UUID, **columns: object) -> None:
        async with isolated_db.begin() as db:
            db.add(
                InboxItem(
                    id=uuid4(),
                    project_id=project_id,
                    recipient_id=person.owner_id,
                    subject_id=uuid4(),
                    updated_at=datetime.now(UTC),
                    **columns,
                )
            )

    for row in _INBOX_ROWS:
        kind, grade, notice_code, has_round, has_run, stored = row
        columns = {
            'kind': kind,
            'grade': grade,
            'notice_code': notice_code,
            'round_id': UUID(world.round_id) if has_round else None,
            'run_id': run_id if has_run else None,
        }
        try:
            await store(project, **columns)
        except IntegrityError:
            assert not stored, row
        else:
            assert stored, row

    # The round has to belong to the item's project.
    with pytest.raises(IntegrityError, match='foreign key'):
        await store(other, kind='notice', grade='info', notice_code='round_ready', round_id=UUID(world.round_id))


async def test_one_open_inbox_item_per_recipient_and_subject(
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """A resolved or withdrawn item leaves room for a new one about the same subject."""
    now = datetime.now(UTC)
    async with isolated_db.begin() as db:
        project = (await projects.create_project(db, key='QA', name='QA')).id
        owner = await add_human(db, email='inbox@example.org', hashed_password='fixture', role='user')
    subject = uuid4()

    def item(**ended: datetime) -> InboxItem:
        return InboxItem(
            id=uuid4(),
            project_id=project,
            recipient_id=owner,
            kind='judgment',
            subject_id=subject,
            grade='action_required',
            updated_at=now,
            **ended,
        )

    async with isolated_db.begin() as db:
        db.add_all([item(resolved_at=now), item(withdrawn_at=now), item()])
    with pytest.raises(IntegrityError):
        async with isolated_db.begin() as db:
            db.add(item())
