from typing import Any


def error_envelope(*, code: int, msg: str, data: Any = None, trace_id: str | None = None) -> dict[str, Any]:
    """Build the failure body of every error status.

    Every handler, middleware, and probe that answers a failure uses this one shape. It stays a
    plain dict because the body-limit middleware encodes it before any request context exists.

    :param code: Business error code, or the HTTP status when the failure has none
    :param msg: Message the client shows
    :param data: Optional business error data
    :param trace_id: The request's trace id; omitted, never a placeholder, when the request has no context
    :return: The JSON-ready failure body
    """
    body: dict[str, Any] = {'code': code, 'msg': msg, 'success': False, 'data': data}
    if trace_id is not None:
        body['trace_id'] = trace_id
    return body
