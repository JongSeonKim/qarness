"""Contract constants defined once for the standalone mock daemon."""

CLI_VERSION = 'mock'
REQUEST_TTL_SECONDS = 300
RESPONSE_TIMEOUT_SECONDS = 10
CLOCK_SKEW_SECONDS = 5
SUPPORTED_PROTOCOL_VERSION = 1
OLD_PROTOCOL_VERSION = 0
DAEMON_VERSION = '0.1.0+mock'
CLIENT_CAPABILITIES = ('exec', 'review', 'artifacts')
# Negotiated only over WSS, the transport the controller can send on by itself.
WAKE_CAPABILITY = 'wake'
HEARTBEAT_INTERVAL_SECONDS = 15
RECONCILE_INTERVAL_SECONDS = 30
HTTPS_POLL_SECONDS = 5
WS_RECONNECT_SECONDS = (1, 2, 4, 8, 16, 30)
FINISH_RETRY_SECONDS = (1, 2, 4, 8, 16, 30)
SLOTS_PER_OS_USER = 2
SLOTS_PER_PROVIDER = 1
DEVICE_CODE_GRANT_TYPE = 'urn:ietf:params:oauth:grant-type:device_code'
DEVICE_CODE_INTERVAL_SECONDS = 5
DEVICE_CODE_SLOW_DOWN_ADD_SECONDS = 5
CALLBACK_MAX_BODY_BYTES = 8192
CALLBACK_PATH = '/callback'
CALLBACK_REFUSED_TEXT = '이 연결 요청을 처리할 수 없습니다. PC에서 연결을 다시 시작하세요.'
CALLBACK_HEADERS = {
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
}
SCENES = (
    'normal',
    'token-lost',
    'not-ready',
    'old-protocol',
    'review-unsupported',
    'login-expired',
    'model-gone',
    'late',
    'silent',
    'claim-lost',
    'grant-lost',
    'fail',
    'blocked',
    'cli-error',
    'model-unconfirmed',
    'model-mismatch',
    'file-missing',
    'file-secret',
    'upload-cut',
    'resend',
    'slow',
    'stop-unconfirmed',
    'crash',
)
DEFAULT_SCENE = 'normal'
NOT_READY_REASON = 'ledger_unavailable'
REVIEW_UNSUPPORTED_REASON = 'review_unavailable'
LOGIN_EXPIRED_REASON = 'login_required'
LOGIN_EXPIRED_PROVIDER = 'claude_code'
LATE_SAMPLE_SECONDS = 60
SILENCE_SECONDS = 100
DEVICE_NAME_PREFIX = '모의 · '
# How long a task stays running, long enough to be seen on the screens.
EXECUTE_SECONDS = 3
SLOW_SECONDS = 180
STOP_RESULT_SECONDS = 2
STOP_UNCONFIRMED_SECONDS = 60
CRASH_RESTART_SECONDS = 10
RESOLVED_CONFIRM_SECONDS = 60
MOCK_PREFIX = '[모의]'
CLI_ERROR_REASON = 'cli_error'
MISMATCHED_MODEL = 'mock-other'
MOCK_FILE_NOTICE = '모의 결과 · 실제 실행 아님'
UPLOAD_CHUNK_BYTES = 2048
