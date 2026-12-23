from typing import TYPE_CHECKING

from backend.app.daemon.api.v1 import auth, control, registration

if TYPE_CHECKING:
    from fastapi import FastAPI

    from backend.common.response.openapi import OpenAPIResponses


def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
    app.include_router(registration.router, prefix='/v1', tags=['실행 환경 등록'])
    app.include_router(auth.router, prefix='/v1', tags=['실행 환경 인증'])
    app.include_router(control.router, prefix='/v1', tags=['실행 환경 제어'])
