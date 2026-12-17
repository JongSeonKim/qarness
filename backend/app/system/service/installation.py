import re

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from backend.app.system import model as system_model
from backend.app.system.crud import audit as audit_crud
from backend.app.system.crud import installation as installation_crud
from backend.app.system.domain.installation import DatabaseVersion

if TYPE_CHECKING:
    from backend.database import AsyncSession


async def read_installation(db: AsyncSession, *, lock: bool = False) -> str | None:
    return await installation_crud.read_instance_id(db, lock=lock)


# The E05 baseline remains the only revision until the first production deploy.
EXPECTED_SCHEMA_REVISION = '0001'


async def read_database_version(db: AsyncSession) -> DatabaseVersion:
    number = await installation_crud.read_postgres_version_number(db)
    revisions = await installation_crud.read_schema_revisions(db)
    major, minor = divmod(number, 10000)
    if not 10 <= major <= 999 or not 0 <= minor <= 999:
        raise ValueError('Unexpected PostgreSQL version')
    if len(revisions) != 1 or re.fullmatch(r'[a-zA-Z0-9_]{1,32}', revisions[0]) is None:
        raise ValueError('Unexpected migration state')
    return DatabaseVersion(f'{major}.{minor}', revisions[0])


async def has_baseline(db: AsyncSession) -> bool:
    return await installation_crud.read_schema_revisions(db) == [EXPECTED_SCHEMA_REVISION]


async def has_admin_creation(db: AsyncSession) -> bool:
    return await audit_crud.has_admin_creation(db)


def record_admin_creation(db: AsyncSession, account_id: UUID) -> None:
    audit_crud.insert_event(
        db,
        system_model.Audit(
            id=uuid4(),
            event='first_admin_created',
            source='server_cli',
            subject_type='user',
            subject_id=account_id,
            request_id=uuid4(),
            outcome='success',
        ),
    )
