import pytest

from backend.app.user.service import passwords

pytestmark = pytest.mark.unit


async def test_temporary_password_retries_until_it_contains_a_letter_and_a_digit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip candidates that lack either required character class before hashing."""
    expected = 'abcdefghjkmnpq23'
    candidates = iter('a' * 16 + '2' * 16 + expected)
    monkeypatch.setattr(passwords.secrets, 'choice', lambda _: next(candidates))

    secret, hashed = await passwords.new_temporary()

    assert secret == expected
    assert await passwords.verify_password(expected, hashed)
