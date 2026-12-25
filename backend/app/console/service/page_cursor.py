"""Page keys the server signs, so that one answers only the request it was issued for."""

import base64
import hmac

from backend.common.exception.contract_failure import ContractFailureError


def _tag(key: bytes | None, context: bytes, payload: bytes) -> bytes:
    if key is None:
        raise ContractFailureError('UNAVAILABLE')
    return hmac.digest(key, context + b'\0' + payload, 'sha256')


def seal(key: bytes | None, context: bytes, payload: bytes) -> str:
    """The opaque page key of ``payload``, good only together with the same ``context``."""
    return base64.urlsafe_b64encode(_tag(key, context, payload) + payload).rstrip(b'=').decode('ascii')


def unseal(key: bytes | None, context: bytes, value: str) -> bytes:
    """The payload of a page key this server issued for ``context``; any other text is an invalid request."""
    try:
        signed = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    except ValueError:
        raise ContractFailureError('INVALID_PAYLOAD') from None
    if base64.urlsafe_b64encode(signed).rstrip(b'=').decode('ascii') == value:
        tag, payload = signed[:32], signed[32:]
        if hmac.compare_digest(tag, _tag(key, context, payload)):
            return payload
    raise ContractFailureError('INVALID_PAYLOAD')
