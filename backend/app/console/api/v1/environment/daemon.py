from fastapi import APIRouter, Request

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.environment import EnvironmentView
from backend.app.console.service import environment
from backend.app.user.security.session import CurrentActor
from backend.database.db import CurrentReadSession

router = APIRouter()


@router.get('/me/daemon', responses=console_errors(401, 403, 409, 503), response_model_exclude_unset=True)
async def read_initial_environment(request: Request, actor: CurrentActor, db: CurrentReadSession) -> EnvironmentView:
    return await environment.read_environment(
        db, actor.account.id, review_dispatch_enabled=request.app.state.review_dispatch_enabled
    )
