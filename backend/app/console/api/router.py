from typing import TYPE_CHECKING

from fastapi import APIRouter

from backend.app.console.api.responses import account_errors
from backend.app.console.api.v1.accounts import session, users
from backend.app.console.api.v1.catalog import views as catalog
from backend.app.console.api.v1.operations import environment, views
from backend.app.user.security import CurrentActor  # ruff:ignore[typing-only-first-party-import]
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


_author = APIRouter()


@_author.post('/tools/{tool}', responses=account_errors(401, 409, 503))
def reject_unissued_author_credential(tool: str) -> None:
    # Story 5.2 supplies the only author credential issuer.
    raise ContractFailureError('SESSION_EXPIRED')


def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
    for router in (session.router, users.router):
        app.include_router(router, prefix=settings.console_api_path, tags=['콘솔 계정'])
    app.include_router(environment.router, prefix=settings.console_api_path, tags=['실행 환경'])
    app.include_router(views.router, prefix=settings.console_api_path, tags=['관리자 운영'])
    app.include_router(catalog.router, prefix=settings.console_api_path, tags=['콘솔 프로젝트·카탈로그'])
    app.include_router(_boundary, prefix=settings.console_api_path, tags=['콘솔 계정'])
    app.include_router(_author, prefix=f'{settings.FASTAPI_API_V1_PATH}/author', tags=['작성 인증'])
