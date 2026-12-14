"""일회성 설정 비밀의 형식 검사와 비밀 파일 생성 명령."""

import base64
import hashlib
import stat

from typing import TYPE_CHECKING

import pytest

from backend.app.system.domain.installation import SetupSecretFormatError, decode_setup_secret, setup_digest
from backend.scripts import setup_secret

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def test_new_secret_file_is_private_and_decodes_to_32_bytes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`setup_secret new`는 0600 파일에 32바이트 비밀을 적고, 비밀 값을 출력하지 않으며, 있는 파일을 덮어쓰지 않는다."""
    out = tmp_path / 'setup_secret'

    assert setup_secret.main(['new', '--out', str(out)]) == 0

    text = out.read_text().removesuffix('\n')
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert len(decode_setup_secret(text)) == 32
    assert text not in capsys.readouterr().out

    assert setup_secret.main(['new', '--out', str(out)]) == 1
    assert out.read_text().removesuffix('\n') == text


def test_digest_is_sha256_of_decoded_bytes() -> None:
    """저장하는 digest는 디코드한 32바이트의 SHA-256이다."""
    raw = bytes(range(32))
    text = base64.urlsafe_b64encode(raw).rstrip(b'=').decode()

    assert setup_digest(decode_setup_secret(text)) == hashlib.sha256(raw).digest()


@pytest.mark.parametrize(
    'text',
    [
        base64.urlsafe_b64encode(bytes(32)).decode(),  # 패딩이 붙은 44자
        base64.b64encode(b'\xfb' * 32).decode().rstrip('='),  # 표준 base64(+/)
        'A' * 42 + 'B',  # 남는 비트가 0이 아닌 비정규 표현
        'A' * 42,
        ' ' + 'A' * 42,
    ],
)
def test_malformed_secret_is_rejected(text: str) -> None:
    """패딩 없는 정규 base64url 43자가 아니면 거절한다."""
    with pytest.raises(SetupSecretFormatError):
        decode_setup_secret(text)
