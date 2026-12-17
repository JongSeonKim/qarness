from typing import TYPE_CHECKING

from backend.app.console.schema.environment import (
    BlockedExecution,
    EnvironmentView,
    Providers,
    UnobservedProvider,
    UnsetProfile,
)
from backend.app.user.service import accounts

if TYPE_CHECKING:
    from uuid import UUID

    from backend.database import AsyncSession


async def read_environment(db: AsyncSession, actor_id: UUID) -> EnvironmentView:
    profiles = await accounts.list_builtin_profile_ids(db, actor_id)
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
