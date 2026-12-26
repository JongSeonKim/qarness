from typing import Any


def error_envelope(*, code: int, msg: str, data: Any = None, trace_id: str | None = None) -> dict[str, Any]:
    # Middleware encodes this dict directly, so it must work without a request trace ID.
    body: dict[str, Any] = {'code': code, 'msg': msg, 'success': False, 'data': data}
    if trace_id is not None:
        body['trace_id'] = trace_id
    return body
