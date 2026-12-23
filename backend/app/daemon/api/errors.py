from backend.utils.serializers import MsgSpecJSONResponse

_NO_STORE = {'Cache-Control': 'no-store'}


def plain_error(code: str, *, status: int, retryable: bool, retry_after: int = 0) -> MsgSpecJSONResponse:
    headers = dict(_NO_STORE)
    if retry_after:
        headers['Retry-After'] = str(retry_after)
    return MsgSpecJSONResponse({'error': {'code': code, 'retryable': retryable}}, status_code=status, headers=headers)


def oauth_error(error: str, *, status: int = 400) -> MsgSpecJSONResponse:
    return MsgSpecJSONResponse({'error': error}, status_code=status, headers=_NO_STORE)
