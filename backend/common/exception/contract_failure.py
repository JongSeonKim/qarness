_STATUS: dict[str, int] = {
    'INVALID_CREDENTIALS': 401,
    'SESSION_EXPIRED': 401,
    'TEMPORARY_PASSWORD_EXPIRED': 401,
    'ORIGIN_MISMATCH': 403,
    'FORBIDDEN': 403,
    'ACCOUNT_DISABLED': 403,
    'SELF_RESET_FORBIDDEN': 403,
    'PASSWORD_CHANGE_REQUIRED': 403,
    'NOT_FOUND': 404,
    'ADMIN_REQUIRED': 409,
    'EMAIL_IN_USE': 409,
    'PASSWORD_CHANGE_NOT_REQUIRED': 409,
    'STALE_REVISION': 409,
    'INVALID_PAYLOAD': 422,
    'RATE_LIMITED': 429,
    'UNAVAILABLE': 503,
}


class ContractFailureError(Exception):
    def __init__(self, code: str, *, retry_after: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.status = _STATUS[code]
        self.retry_after = retry_after
