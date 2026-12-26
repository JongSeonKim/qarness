# Resolve targets in the transaction and wake them after commit so a claim sees the new work.
# Claims need no wake because the PC is already asking.

from collections.abc import Callable, Collection
from typing import TYPE_CHECKING

from backend.app.execution.service import dispatch
from backend.app.user.service import daemon_control
from backend.common.control_connections import WakeTarget

if TYPE_CHECKING:
    from backend.database import AsyncSession

type Wake = Callable[[Collection[WakeTarget]], None]


async def targets(db: AsyncSession) -> list[WakeTarget]:
    owners = await dispatch.owners_to_wake(db)
    if not owners:
        return []
    return await daemon_control.find_wake_sessions(db, owners)
