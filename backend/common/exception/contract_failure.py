_STATUS: dict[str, int] = {
    'ASSIGNEES_CHANGED': 409,
    'ROUND_FROZEN': 409,
    'ROUND_ASSIGNEE_REQUIRED': 409,
    'DEFAULTS_CHANGED': 409,
    'INVALID_CREDENTIALS': 401,
    'SESSION_EXPIRED': 401,
    'TEMPORARY_PASSWORD_EXPIRED': 401,
    'ORIGIN_MISMATCH': 403,
    'FORBIDDEN': 403,
    'WRONG_OWNER': 403,
    'ACCOUNT_DISABLED': 403,
    'SELF_RESET_FORBIDDEN': 403,
    'PASSWORD_CHANGE_REQUIRED': 403,
    'NOT_FOUND': 404,
    'ADMIN_REQUIRED': 409,
    'EMAIL_IN_USE': 409,
    'PROJECT_KEY_TAKEN': 409,
    'TOOL_NAME_TAKEN': 409,
    'CATEGORY_NAME_TAKEN': 409,
    'CATEGORY_DELETED': 409,
    'LAST_ADMIN_REQUIRED': 409,
    'PAIRING_EXPIRED': 409,
    'PAIRING_USED': 409,
    'BUILTIN_PROFILE': 409,
    'LOGIN_REQUIRED': 409,
    'NOT_CONNECTED': 409,
    'PROFILE_NAME_TAKEN': 409,
    'PROFILE_CHANGED': 409,
    'PROFILE_REQUIRED': 409,
    'PROFILE_UNAVAILABLE': 409,
    'PROVIDER_DISABLED': 409,
    'PROVIDER_IN_USE': 409,
    'PROVIDER_NOT_INSTALLED': 409,
    'UPDATE_REQUIRED': 409,
    'REGISTRATION_CONFLICT': 409,
    'STALE_GENERATION': 409,
    'PROPOSAL_PENDING': 409,
    'STALE_REVISION': 409,
    'ALREADY_DECIDED': 409,
    'REQUEST_CHANGED': 409,
    'ATTEMPT_CHANGED': 409,
    'ALREADY_ENDED': 409,
    'USE_STOP': 409,
    'STOP_REQUESTED': 409,
    'INVALID_STATE': 409,
    'INVALID_EFFORT': 422,
    'INVALID_MODEL': 422,
    'INVALID_PAYLOAD': 422,
    'RATE_LIMITED': 429,
    'INTERNAL': 500,
    'UNAVAILABLE': 503,
    'STORAGE_UNAVAILABLE': 503,
    'RETRY_LATER': 503,
}


class ContractFailureError(Exception):
    def __init__(self, code: str, *, retry_after: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.status = _STATUS[code]
        self.retry_after = retry_after


class AuthorCredentialsError(ContractFailureError):
    def __init__(self) -> None:
        super().__init__('INVALID_CREDENTIALS')
