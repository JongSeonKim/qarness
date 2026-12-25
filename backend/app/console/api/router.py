from typing import TYPE_CHECKING

from fastapi import APIRouter

from backend.app.console.api.v1 import case_runs, events, inbox, rounds
from backend.app.console.api.v1.accounts import author_keys, session, users
from backend.app.console.api.v1.catalog import categories, permissions, projects, test_cases, tools
from backend.app.console.api.v1.environment import daemon, pairings, workload
from backend.app.console.api.v1.operations import audit, system
from backend.app.console.api.v1.proposals import decisions
from backend.app.user.security.session import CurrentActor  # ruff:ignore[typing-only-first-party-import]
from backend.common.exception.contract_failure import ContractFailureError
from backend.core.conf import settings

if TYPE_CHECKING:
    from fastapi import FastAPI

    from backend.common.response.openapi import OpenAPIResponses

_boundary = APIRouter()


@_boundary.api_route('/{path:path}', methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE'], include_in_schema=False)
def guard_unimplemented_console_route(_actor: CurrentActor) -> None:
    # Preserve the session boundary for reserved console URLs before their features land.
    raise ContractFailureError('NOT_FOUND')


def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
    for router in (session.router, users.router, author_keys.router):
        app.include_router(router, prefix=settings.console_api_path, tags=['콘솔 계정'])
    app.include_router(daemon.router, prefix=settings.console_api_path, tags=['실행 환경'])
    app.include_router(pairings.router, prefix=settings.console_api_path, tags=['실행 환경'])
    app.include_router(workload.router, prefix=settings.console_api_path, tags=['실행 환경'])
    for router in (audit.router, system.router):
        app.include_router(router, prefix=settings.console_api_path, tags=['관리자 운영'])
    for router in (projects.router, permissions.router, categories.router, test_cases.router, tools.router):
        app.include_router(router, prefix=settings.console_api_path, tags=['콘솔 프로젝트·카탈로그'])
    app.include_router(decisions.router, prefix=settings.console_api_path, tags=['제안'])
    app.include_router(rounds.router, prefix=settings.console_api_path, tags=['회차'])
    app.include_router(events.router, prefix=settings.console_api_path, tags=['회차'])
    app.include_router(case_runs.router, prefix=settings.console_api_path, tags=['회차'])
    app.include_router(inbox.router, prefix=settings.console_api_path, tags=['회차'])
    app.include_router(_boundary, prefix=settings.console_api_path, tags=['콘솔 계정'])
