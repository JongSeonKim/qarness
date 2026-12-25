import math
import string

import pytest

from argon2 import Type, extract_parameters

from backend.app.user.service import passwords, prepare_account

pytestmark = pytest.mark.unit


async def test_account_password_hashes_use_production_argon2() -> None:
    """Keep the production Argon2 parameters for new accounts, password changes and unknown emails."""
    value = 'Fixture password 7'
    _, initial_hash = prepare_account('owner@example.org', value)
    changed_hash = await passwords.hash_password(value)
    for encoded in (initial_hash, changed_hash, passwords._DUMMY_HASH):
        params = extract_parameters(encoded)
        assert (params.type, params.memory_cost, params.time_cost, params.parallelism) == (Type.ID, 19456, 2, 1)


def test_temporary_password_entropy_after_rejection() -> None:
    """Count only 16-character passwords that contain an ASCII letter and a digit."""
    alphabet = set(passwords.TEMPORARY_ALPHABET)
    without_digits = alphabet.difference(string.digits)
    without_letters = alphabet.difference(string.ascii_letters)
    without_both = without_digits & without_letters

    assert len(alphabet) == len(passwords.TEMPORARY_ALPHABET) == 59
    assert (len(without_digits), len(without_letters), len(without_both)) == (51, 10, 2)
    length = 16
    valid_count = (
        len(alphabet) ** length
        - len(without_digits) ** length
        - len(without_letters) ** length
        + len(without_both) ** length
    )
    assert math.log2(valid_count) >= 93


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
