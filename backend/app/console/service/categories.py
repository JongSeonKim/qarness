from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from backend.app.catalog.service import categories, revisions
from backend.app.console.schema.catalog import CategoryDeleted, CategoryItem
from backend.app.console.service import catalog_responses, project_access, write_access
from backend.app.system.service import audit
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import request_transaction

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from uuid import UUID

    from backend.app.catalog.service.projects import ProjectRecord
    from backend.app.console.schema.catalog import CategoryCreate, CategoryDelete, CategoryRename
    from backend.app.user.service.sessions import Principal, SessionIdentity
    from backend.database import AsyncSession
    from backend.database.db import SessionFactory


async def list_categories(db: AsyncSession, actor: Principal, project_id: UUID) -> list[CategoryItem]:
    await project_access.project_for(db, actor, project_id)
    return [catalog_responses.category_item(item) for item in await categories.list_categories(db, project_id)]


@asynccontextmanager
async def _managed_project(
    identity: SessionIdentity, sessions: SessionFactory, project_id: UUID
) -> AsyncGenerator[tuple[AsyncSession, Principal, ProjectRecord]]:
    """Recheck the administrator and hold the project lock for one category write."""
    async with request_transaction(sessions) as db:
        actor = await write_access.recheck_write_permission(identity, db, 'console.project.manage', admin=True)
        project = await project_access.project_for(db, actor, project_id, lock=True)
        try:
            yield db, actor, project
        except categories.CategoryNotFoundError:
            raise ContractFailureError('NOT_FOUND') from None
        except categories.CategoryDeletedError:
            raise ContractFailureError('CATEGORY_DELETED') from None
        except categories.CategoryNameTakenError:
            raise ContractFailureError('CATEGORY_NAME_TAKEN') from None
        except revisions.StaleRevisionError:
            raise ContractFailureError('STALE_REVISION') from None


def _record(
    db: AsyncSession,
    actor: Principal,
    project: ProjectRecord,
    *,
    event: audit.AuditEvent,
    category_id: UUID,
    request_id: UUID,
    private: dict[str, object],
) -> None:
    audit.record_category_event(
        db,
        event=event,
        category_id=category_id,
        project_id=project.id,
        project_name=project.name,
        actor_id=actor.account.id,
        actor_role=actor.role,
        request_id=request_id,
        private=private,
    )


async def create_category(
    identity: SessionIdentity, sessions: SessionFactory, project_id: UUID, body: CategoryCreate, event_id: UUID
) -> CategoryItem:
    async with _managed_project(identity, sessions, project_id) as (db, actor, project):
        created = await categories.create_category(db, project_id, body.name)
        _record(
            db,
            actor,
            project,
            event=audit.AuditEvent.TC_CATEGORY_CREATED,
            category_id=created.id,
            request_id=event_id,
            private={'name': created.name},
        )
        return catalog_responses.category_item(created)


async def rename_category(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    category_id: UUID,
    body: CategoryRename,
    event_id: UUID,
) -> CategoryItem:
    async with _managed_project(identity, sessions, project_id) as (db, actor, project):
        renamed, previous = await categories.rename_category(
            db, project_id, category_id, name=body.name, expected_name=body.expected_name
        )
        if previous is not None:
            _record(
                db,
                actor,
                project,
                event=audit.AuditEvent.TC_CATEGORY_RENAMED,
                category_id=category_id,
                request_id=event_id,
                private={'previousName': previous, 'name': renamed.name},
            )
        return catalog_responses.category_item(renamed)


async def delete_category(
    identity: SessionIdentity,
    sessions: SessionFactory,
    project_id: UUID,
    category_id: UUID,
    body: CategoryDelete,
    event_id: UUID,
) -> CategoryDeleted:
    async with _managed_project(identity, sessions, project_id) as (db, actor, project):
        removed = await categories.delete_category(
            db,
            project_id,
            category_id,
            expected_name=body.expected_name,
            expected_tc_count=body.expected_tc_count,
            actor_id=actor.account.id,
        )
        _record(
            db,
            actor,
            project,
            event=audit.AuditEvent.TC_CATEGORY_DELETED,
            category_id=category_id,
            request_id=event_id,
            private={'name': body.expected_name, 'removedCount': removed},
        )
        return CategoryDeleted(removed_count=removed)
