from typing import TYPE_CHECKING

from backend.app.author.api import router as author
from backend.app.console.api import router as console
from backend.app.daemon.api import router as daemon

if TYPE_CHECKING:
    from fastapi import FastAPI


def include_routers(app: FastAPI) -> None:
    console.include_routers(app)
    author.include_routers(app)
    daemon.include_routers(app)
