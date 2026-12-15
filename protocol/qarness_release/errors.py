"""Stable error codes for release verification."""

from enum import StrEnum


class ErrorCode(StrEnum):
    ISSUER_UNKNOWN = 'ISSUER_UNKNOWN'
    TEST_KEY_IN_PRODUCTION = 'TEST_KEY_IN_PRODUCTION'
    SIGNATURE_INVALID = 'SIGNATURE_INVALID'
    NON_CANONICAL = 'NON_CANONICAL'
    CHANNEL_MISMATCH = 'CHANNEL_MISMATCH'
    MANIFEST_NOT_APPROVED = 'MANIFEST_NOT_APPROVED'
    TRUST_CONFIG_INVALID = 'TRUST_CONFIG_INVALID'
    TRUST_PIN_MISMATCH = 'TRUST_PIN_MISMATCH'
    IMAGE_REF_INVALID = 'IMAGE_REF_INVALID'
    MALFORMED = 'MALFORMED'


class ReleaseError(ValueError):
    """A release error with a machine-readable code and a safe message."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
