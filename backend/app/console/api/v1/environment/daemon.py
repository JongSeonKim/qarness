from fastapi import APIRouter

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.environment import EnvironmentView
from backend.app.console.service import environment
from backend.app.user.security.session import CurrentActor
from backend.database.db import CurrentReadSession

router = APIRouter()


@router.get('/me/daemon', responses=console_errors(401, 403, 409, 503))
async def read_initial_environment(actor: CurrentActor, db: CurrentReadSession) -> EnvironmentView:
    return await environment.read_environment(db, actor.account.id)
