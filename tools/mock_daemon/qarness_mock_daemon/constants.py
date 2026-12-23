"""Contract constants defined once for the standalone mock daemon."""

CLI_VERSION = 'mock'
REQUEST_TTL_SECONDS = 300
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
