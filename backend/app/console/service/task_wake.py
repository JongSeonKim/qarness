"""Which PCs to tell, after a transaction commits, that work may now be waiting for them.

A use case that queues work, removes a waiting run, frees a slot or opens a retry reads the targets inside its
transaction and sends to them only once that has committed. A claim does not, as its PC is already asking.
"""

from collections.abc import Callable, Collection
from itertools import starmap
from typing import TYPE_CHECKING

from backend.app.execution.service import dispatch
from backend.app.user.service import daemon as user_daemon
from backend.common.control_connections import WakeTarget

if TYPE_CHECKING:
    from backend.database import AsyncSession

type Wake = Callable[[Collection[WakeTarget]], None]


async def targets(db: AsyncSession) -> list[WakeTarget]:
    """The current PC sessions of the owners this transaction left with work to take."""
    owners = await dispatch.owners_to_wake(db)
    if not owners:
        return []
    return list(starmap(WakeTarget, await user_daemon.find_wake_sessions(db, owners)))
