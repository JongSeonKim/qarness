"""Which PCs to tell, after a transaction commits, that work may now be waiting for them.

A use case that queues work, removes a waiting run, frees a slot or opens a retry reads the targets inside its
transaction and sends to them only once that has committed. A claim does not, as its PC is already asking.
"""

from collections.abc import Callable, Collection
from typing import TYPE_CHECKING

from backend.app.execution.service import dispatch
from backend.app.user.service import daemon as user_daemon
from backend.common.control_connections import WakeTarget

if TYPE_CHECKING:
    from backend.database import AsyncSession

type Wake = Callable[[Collection[WakeTarget]], None]


async def targets(db: AsyncSession) -> list[WakeTarget]:
    """The current PC sessions of the owners this transaction left with work to take."""
    found = [(owner, await user_daemon.find_wake_session(db, owner)) for owner in await dispatch.owners_to_wake(db)]
    return [WakeTarget(owner, *session) for owner, session in found if session is not None]
