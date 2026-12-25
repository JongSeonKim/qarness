"""Shared server constants from the PC control contract."""

from datetime import UTC, datetime

REQUEST_TTL_SECONDS = 300
PREFLIGHT_MAX_AGE_SECONDS = 60
PREFLIGHT_ACCEPTED_SECONDS = 300
AUTHORIZATION_CODE_TTL_SECONDS = 60
CLOCK_SKEW_SECONDS = 5
FIRST_HELLO_SECONDS = 60
# A heartbeat observed this long ago is not adopted, and a connection this long without one is unconfirmed.
STALE_AFTER_SECONDS = 45
OFFLINE_AFTER_SECONDS = 90
READINESS_MAX_AGE_SECONDS = 60
VIEW_SWEEP_INTERVAL_SECONDS = 5
SUPPORTED_PROTOCOL_VERSION = 1
SERVER_CAPABILITIES = ('exec', 'artifacts', 'wake')
# Evidence files and their temporary upload space, from the PC control contract.
ARTIFACT_MAX_BYTES = 10_485_760
UPLOAD_TEMP_MAX_CONCURRENT = 4
UPLOAD_TEMP_MAX_TOTAL_BYTES = 41_943_040
UPLOAD_TEMP_IDLE_SECONDS = 300
# How long a lost finish waits for the artifact row lock before leaving its object in place.
EVIDENCE_LOOKUP_LOCK_TIMEOUT_MS = 2000
RECENT_REQUESTS_PER_SESSION = 32
# Unduplicated termination updates one tasks.reconcile may process.
TERMINATION_UPDATES_PER_RECONCILE = 50
DEVICE_CREDENTIAL_TTL_DAYS = 30
DEVICE_CODE_INTERVAL_SECONDS = 5
DEVICE_CODE_SLOW_DOWN_ADD_SECONDS = 5
USER_CODE_ALPHABET = 'BCDFGHJKLMNPQRSTVWXZ'
USER_CODE_LENGTH = 8
USER_CODE_PATTERN = rf'^[{USER_CODE_ALPHABET}]{{4}}-[{USER_CODE_ALPHABET}]{{4}}$'
# The loopback address a PC listens on for the browser's answer.
CALLBACK_URI_PATTERN = (
    r'^http://127\.0\.0\.1:([1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|'
    r'65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])/callback$'
)
USER_CODE_ATTEMPTS_PER_ACCOUNT = 5
RATE_WINDOW_SECONDS = 60
PREPARE_RATE_LIMIT_PER_IP = 10
AUTH_RATE_LIMIT_PER_IP = 60
PAIRING_CLEANUP_GRACE_SECONDS = 86_400
DAEMON_BODY_MAX_BYTES = 262_144


def plain_error_body(code: str, *, retryable: bool) -> dict[str, object]:
    """The error body of the PC control endpoints under ``/v1``."""
    return {'error': {'code': code, 'retryable': retryable}}


def format_contract_time(value: datetime) -> str:
    """Format a UTC timestamp exactly as the PC control contract writes Time."""
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'
