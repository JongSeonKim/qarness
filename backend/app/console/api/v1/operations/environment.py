from fastapi import APIRouter, Request

from backend.app.console.api.v1.accounts.contract import AccountRoute, account_errors
from backend.app.console.api.v1.accounts.security import principal_for
from backend.app.console.schema.environment import (
    BlockedExecution,
    EnvironmentView,
    Providers,
    UnobservedProvider,
    UnsetProfile,
)
from backend.app.user.service import accounts
from backend.database.db import CurrentReadSession

router = APIRouter(route_class=AccountRoute)


@router.get('/me/daemon', responses=account_errors(401, 403, 409, 503))
async def read_initial_environment(request: Request, db: CurrentReadSession) -> EnvironmentView:
    actor = await principal_for(request, db)
    profiles = await accounts.list_builtin_profile_ids(db, actor.account.id)
    return EnvironmentView(
        installations=[],
        tc_execution=BlockedExecution(),
        update=None,
        providers=Providers(codex=UnobservedProvider(efforts={}), claude=UnobservedProvider(efforts={})),
        profiles=[
            UnsetProfile(profile_id=profile_id, kind='tc_default' if kind == 'tc_default' else 'review_default')
            for profile_id, kind in profiles
        ],
    )
