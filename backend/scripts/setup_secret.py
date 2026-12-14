"""일회성 설정 비밀 파일을 만든다.

    python -m backend.scripts.setup_secret new --out ~/.config/qarness-web/local/secrets/setup_secret

32바이트 난수를 패딩 없는 base64url 43자로 적는다. 파일은 0600 권한으로 새로 만들며, 이미 있으면 덮어쓰지 않는다.
비밀 값은 화면이나 로그에 내지 않는다. 소유자는 첫 설정(S1)에서 이 파일의 내용을 입력하고, 설정을 마치면 지운다.
"""

import argparse
import base64
import os
import secrets
import sys

from pathlib import Path

from backend.app.system.domain.installation import SETUP_SECRET_BYTES


def new_secret_text() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(SETUP_SECRET_BYTES)).rstrip(b'=').decode()


def write_new_secret(path: Path) -> None:
    """`path`에 새 비밀을 0600으로 만든다. 파일이 이미 있으면 FileExistsError다."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, (new_secret_text() + '\n').encode())
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='setup_secret', description='일회성 설정 비밀 파일을 만든다.')
    commands = parser.add_subparsers(dest='command', required=True)
    new = commands.add_parser('new', help='새 비밀 파일을 0600으로 만든다')
    new.add_argument('--out', type=Path, required=True, help='만들 파일 경로(이미 있으면 실패)')
    args = parser.parse_args(argv)

    out: Path = args.out.expanduser()
    try:
        write_new_secret(out)
    except FileExistsError:
        print(f'이미 파일이 있어 덮어쓰지 않습니다: {out}', file=sys.stderr)
        return 1
    except OSError as exc:
        print(f'파일을 만들지 못했습니다: {out} ({exc.strerror})', file=sys.stderr)
        return 1
    print(f'설정 비밀 파일을 만들었습니다: {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
