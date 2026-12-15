from starlette_context.plugins import RequestIdPlugin

from backend.common.context import ctx


def get_request_trace_id() -> str | None:
    """Return the trace id issued to the current request, or None outside a request context."""
    if ctx.exists():
        return ctx.get(RequestIdPlugin.key)
    return None
