from hashlib import sha256
from json import dumps


def key_digest(value: str) -> bytes:
    return sha256(value.encode()).digest()


def body_digest(payload: dict[str, object]) -> bytes:
    return key_digest(dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True))
