from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from backend.app.console.api.responses import CATALOG_ERRORS
from backend.app.console.schema.stream import StreamQuery
from backend.app.console.service import stream as change_stream
from backend.app.user.security.session import (
    TabUserCheck,
    require_human_credential,
)
from backend.common.event_stream import EventStreamResponse
from backend.common.http import COOKIE_NAME
from backend.middleware.concurrency_limit_middleware import UncappedRoute

router = APIRouter(dependencies=[Depends(require_human_credential)], responses=CATALOG_ERRORS)


@router.get(
    '/events',
    # Open streams have their own limit and must not hold the request slots.
    dependencies=[Depends(UncappedRoute())],
    response_class=Response,
    responses={200: {'description': '변경 신호', 'content': {'text/event-stream': {'schema': {'type': 'string'}}}}},
)
async def events(
    request: Request,
    query: Annotated[StreamQuery, Query()],
    verify_tab: TabUserCheck,
    last_event_id: Annotated[str | None, Header()] = None,
) -> Response:
    stream = await change_stream.subscribe(
        request.app.state.change_streams,
        request.cookies.get(COOKIE_NAME),
        project_id=query.project_id,
        # A reconnecting browser repeats its original URL and adds the last ID it received.
        after=last_event_id or query.after,
        verify=verify_tab,
    )
    return EventStreamResponse(stream.encoded(), overdue=stream.overdue, release=stream.release)
