from starlette_context.plugins import RequestIdPlugin

from backend.common.context import ctx


def get_request_trace_id() -> str | None:
    if ctx.exists():
        return ctx.get(RequestIdPlugin.key)
    return None
