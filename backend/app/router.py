"""Every feature's routes, for register_router to include on the application."""

from typing import TYPE_CHECKING

from backend.app.author.api import router as author
from backend.app.console.api import router as console
from backend.app.daemon.api import router as daemon

if TYPE_CHECKING:
    from fastapi import FastAPI

    from backend.common.response.openapi import OpenAPIResponses


def include_routers(app: FastAPI, *, responses: OpenAPIResponses) -> None:
    """Call each feature's api.router.include_routers(app, responses=responses) here.

    Each feature includes its resource routers directly on the app with the
    full versioned prefix, tags, and shared responses.
    """
    console.include_routers(app, responses=responses)
    author.include_routers(app, responses=responses)
    daemon.include_routers(app, responses=responses)
