"""콘솔 권한과 프로젝트 범위 검사."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import true

from backend.common.errors import RequestError

if TYPE_CHECKING:
    from collections.abc import Collection
    from uuid import UUID

    from sqlalchemy.sql.elements import ColumnElement
    from sqlalchemy.sql.expression import SQLColumnExpression


@dataclass(frozen=True, slots=True)
class HumanActor:
    account_id: UUID
    session_id: UUID
    email: str
    roles: frozenset[str]
    permissions: frozenset[str]


def require_permission(actor: HumanActor, permission: str) -> None:
    if permission not in actor.permissions:
        raise RequestError(403, 'PERMISSION_REQUIRED', '이 작업을 할 권한이 없습니다.')


def project_condition(
    actor: HumanActor, project_column: SQLColumnExpression[UUID], assigned_ids: Collection[UUID] = ()
) -> ColumnElement[bool]:
    """프로젝트 조회와 잠금의 WHERE 절에 넣을 조건. 일반 계정은 할당을 주기 전까지 범위가 비어 있다."""
    if 'admin' in actor.roles:
        return true()
    return project_column.in_(assigned_ids)


def require_project_found[T](resource: T | None) -> T:
    """범위 조건을 포함한 조회 결과가 비어 있으면 동일한 404로 응답한다."""
    if resource is None:
        raise RequestError(404, 'PROJECT_NOT_FOUND', '프로젝트를 찾을 수 없습니다.')
    return resource
