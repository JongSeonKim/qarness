import re

import pytest

from backend.app.catalog.domain.project_key import PROJECT_KEY_PATTERN

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('key', 'accepted'),
    [('A0', True), ('ABCDEFGHIJK9', True), ('A', False), ('ABCDEFGHIJKL9', False), ('Qa', False), ('1A', False)],
)
def test_project_key_boundaries(key: str, *, accepted: bool) -> None:
    """키 길이, 시작 대문자, ASCII 대문자와 숫자 제한을 확인한다."""
    assert bool(re.fullmatch(PROJECT_KEY_PATTERN, key)) is accepted
