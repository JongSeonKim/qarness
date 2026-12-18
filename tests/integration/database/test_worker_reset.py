import re

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from sqlalchemy import func, select, table, text

from backend.app.catalog.model import Project, SutTarget
from backend.app.user.service import add_human
from tests.support.database import reset_statement

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = pytest.mark.integration


async def test_worker_reset_covers_the_migrated_schema(isolated_db: async_sessionmaker[AsyncSession]) -> None:
    """Delete committed rows from every mutable table while preserving seeds and migration state."""
    baseline = {'alembic_version', 'evidence_rule', 'guide', 'instance', 'permission', 'role', 'role_permission'}
    project_id = uuid4()
    async with isolated_db.begin() as db:
        await add_human(db, email='reset-fixture@example.org', hashed_password='fixture', role='admin')
        db.add(Project(id=project_id, project_key='QA', name='Reset fixture'))
        await db.flush()
        db.add(SutTarget(project_id=project_id, name='default', url='https://sut.example.org', kind='none'))

    async with isolated_db.begin() as db:
        tables = set(
            await db.scalars(
                text(
                    'SELECT table_name FROM information_schema.tables '
                    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                )
            )
        )
        baseline_counts = {
            name: await db.scalar(select(func.count()).select_from(table(name, schema='public'))) for name in baseline
        }
        assert all(baseline_counts.values())

        connection = await db.connection()
        reset = await connection.run_sync(reset_statement)
        sql = str(reset.compile(dialect=connection.dialect))
        targets = re.findall(r'\bDELETE FROM public\."?([a-z_][a-z_0-9]*)"?', sql)
        assert sorted(targets) == sorted(tables - baseline)

        await db.execute(reset)

    async with isolated_db() as db:
        for name in tables - baseline:
            assert await db.scalar(select(func.count()).select_from(table(name, schema='public'))) == 0, name
        for name, count in baseline_counts.items():
            assert await db.scalar(select(func.count()).select_from(table(name, schema='public'))) == count, name
