from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy.exc import IntegrityError

from backend.app.catalog.service import projects
from backend.app.console.model.changes import Change, StreamHead
from backend.app.console.model.inbox import InboxItem
from backend.app.user.service import add_human

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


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
