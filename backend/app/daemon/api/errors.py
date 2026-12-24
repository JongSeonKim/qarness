from backend.common.daemon_contract import plain_error_body
from backend.utils.serializers import MsgSpecJSONResponse

_NO_STORE = {'Cache-Control': 'no-store'}


def plain_error(code: str, *, status: int, retryable: bool, retry_after: int = 0) -> MsgSpecJSONResponse:
    headers = dict(_NO_STORE)
    if retry_after:
        headers['Retry-After'] = str(retry_after)
    return MsgSpecJSONResponse(plain_error_body(code, retryable=retryable), status_code=status, headers=headers)


def rate_limited(retry_after: int) -> MsgSpecJSONResponse:
    return plain_error('rate_limited', status=429, retryable=True, retry_after=retry_after)


def oauth_error(error: str, *, status: int = 400) -> MsgSpecJSONResponse:
    return MsgSpecJSONResponse({'error': error}, status_code=status, headers=_NO_STORE)
