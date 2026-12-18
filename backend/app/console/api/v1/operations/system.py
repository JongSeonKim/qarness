from datetime import UTC, datetime

from fastapi import APIRouter

from backend.app.console.api.responses import console_errors
from backend.app.console.schema.system import SystemInfo
from backend.app.console.service import system
from backend.app.user.security.session import SystemReader
from backend.core.system_checks import CurrentSystemContext

router = APIRouter()


@router.get('/system', responses=console_errors(401, 403, 409, 503))
async def read_console_system(context: CurrentSystemContext, _actor: SystemReader) -> SystemInfo:
    return system.read_system_info(context.checks, as_of=datetime.now(UTC), channel=context.channel)
