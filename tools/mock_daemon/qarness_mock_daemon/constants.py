"""Contract constants defined once for the standalone mock daemon."""

CLI_VERSION = 'mock'
PROTOCOL_VERSION = 1
REQUEST_TTL_SECONDS = 300
PREFLIGHT_MAX_AGE_SECONDS = 60
PREFLIGHT_ACCEPTED_SECONDS = 300
AUTHORIZATION_CODE_TTL_SECONDS = 60
CLOCK_SKEW_SECONDS = 5
RESPONSE_TIMEOUT_SECONDS = 10
CALLBACK_MAX_BODY_BYTES = 8192
CALLBACK_PATH = '/callback'
CALLBACK_REFUSED_TEXT = '이 연결 요청을 처리할 수 없습니다. PC에서 연결을 다시 시작하세요.'
CALLBACK_HEADERS = {
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
}
SCENES = ('normal', 'not-ready')
DEFAULT_SCENE = 'normal'
NOT_READY_REASON = 'ledger_unavailable'
DEVICE_NAME_PREFIX = '모의 · '
DEVICE_CREDENTIAL_TTL_DAYS = 30
