from typing import TYPE_CHECKING

from backend.app.author.api.v1 import tools
from backend.core.conf import settings

if TYPE_CHECKING:
    from fastapi import FastAPI

    from backend.common.response.openapi import OpenAPIResponses


def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
    app.include_router(tools.router, prefix=f'{settings.FASTAPI_API_V1_PATH}/author', tags=['작성 도구'])
