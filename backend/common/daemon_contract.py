"""Shared server constants from the PC control contract."""

from datetime import UTC, datetime

REQUEST_TTL_SECONDS = 300
PREFLIGHT_MAX_AGE_SECONDS = 60
PREFLIGHT_ACCEPTED_SECONDS = 300
AUTHORIZATION_CODE_TTL_SECONDS = 60
CLOCK_SKEW_SECONDS = 5
FIRST_HELLO_SECONDS = 60
SUPPORTED_PROTOCOL_VERSION = 1
SERVER_CAPABILITIES = ('exec',)
RECENT_REQUESTS_PER_SESSION = 32
DEVICE_CREDENTIAL_TTL_DAYS = 30
DEVICE_CODE_INTERVAL_SECONDS = 5
RATE_WINDOW_SECONDS = 60
PREPARE_RATE_LIMIT_PER_IP = 10
AUTH_RATE_LIMIT_PER_IP = 60
PAIRING_CLEANUP_GRACE_SECONDS = 86_400
DAEMON_BODY_MAX_BYTES = 262_144


def format_contract_time(value: datetime) -> str:
    """Format a UTC timestamp exactly as the PC control contract writes Time."""
    utc = value.astimezone(UTC)
    return f'{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z'
