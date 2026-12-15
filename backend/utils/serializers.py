from typing import Any

from msgspec import json
from starlette.responses import JSONResponse


class MsgSpecJSONResponse(JSONResponse):
    """Response class that serializes data to JSON using the high-performance msgspec library."""

    def render(self, content: Any) -> bytes:
        return json.encode(content)
