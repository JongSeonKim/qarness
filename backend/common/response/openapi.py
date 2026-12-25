"""Type of the OpenAPI ``responses`` entries that routers declare."""

from typing import Any

type OpenAPIResponses = dict[int | str, dict[str, Any]]
