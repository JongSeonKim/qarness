"""역할과 권한 시드. 초기화 명령이 멱등으로 적재하고 `/ready`가 존재를 확인한다."""

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


class AccountKind(StrEnum):
    human = 'human'
    daemon = 'daemon'
    author = 'author'


class RoleCode(StrEnum):
    admin = 'admin'
    user = 'user'
    agent = 'agent'


class PermissionCode(StrEnum):
    qa_read = 'console.qa.read'
    qa_write = 'console.qa.write'
    project_manage = 'console.project.manage'
    user_manage = 'console.user.manage'
    system_read = 'console.system.read'


ROLE_PERMISSIONS: dict[RoleCode, frozenset[PermissionCode]] = {
    RoleCode.admin: frozenset(PermissionCode),
    RoleCode.user: frozenset({PermissionCode.qa_read, PermissionCode.qa_write}),
    # 작성 Agent는 웹 권한이 없다. 서버 허용 목록과 소유자 범위로만 제한한다.
    RoleCode.agent: frozenset(),
}


def effective_permissions(role_grants: frozenset[str], account_effects: Mapping[str, str]) -> frozenset[str]:
    allowed = {code for code, effect in account_effects.items() if effect == 'allow'}
    denied = {code for code, effect in account_effects.items() if effect == 'deny'}
    return (role_grants | allowed) - denied
