"""사람 계정의 이메일과 암호 규칙."""

from string import ascii_uppercase, digits, punctuation

from email_validator import EmailNotValidError, validate_email
from pwdlib import PasswordHash

MIN_PASSWORD_LENGTH = 8

_password_hash = PasswordHash.recommended()


def normalize_email(email: str) -> str | None:
    try:
        return validate_email(email.strip().lower(), check_deliverability=False).normalized
    except EmailNotValidError, UnicodeError:
        return None


def hash_password(password: str) -> str:
    return _password_hash.hash(password.encode('utf-8', 'surrogatepass'))


def verify_password(password: str, stored_hash: str | None) -> bool:
    if stored_hash is None:
        # 계정이 없을 때도 Argon2를 한 번 실행한다.
        hash_password(password)
        return False
    return _password_hash.verify(password.encode('utf-8', 'surrogatepass'), stored_hash)


def meets_password_rules(password: str) -> bool:
    """유효한 UTF-8로 표현되는 코드 포인트 수와 ASCII 대문자, 숫자, 문장부호를 확인한다."""
    try:
        password.encode()
    except UnicodeEncodeError:
        return False
    return len(password) >= MIN_PASSWORD_LENGTH and all(
        any(char in group for char in password) for group in (ascii_uppercase, digits, punctuation)
    )
