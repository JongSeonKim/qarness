from fastapi import FastAPI

from backend import __version__
from backend.app.router import include_routers
from backend.core.conf import settings
from backend.utils.openapi import ensure_unique_route_names, simplify_operation_ids


def register_app() -> FastAPI:
    """Register the FastAPI application."""
    app = FastAPI(
        title=settings.FASTAPI_TITLE,
        version=__version__,
        description=settings.FASTAPI_DESCRIPTION,
        docs_url=settings.FASTAPI_DOCS_URL,
        redoc_url=settings.FASTAPI_REDOC_URL,
        openapi_url=settings.FASTAPI_OPENAPI_URL,
    )

    register_router(app)

    return app


def register_router(app: FastAPI) -> None:
    """Register routes and validate their OpenAPI names."""
    include_routers(app, responses={})
    ensure_unique_route_names(app)
    simplify_operation_ids(app)
