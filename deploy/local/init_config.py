"""로컬 빈 스택의 설정 디렉터리를 처음 한 번 만든다(표준 라이브러리만 쓴다).

    python3 deploy/local/init_config.py                      # ~/.config/qarness-web/local
    python3 deploy/local/init_config.py --dir /tmp/qw-local  # 시험용 디렉터리

만드는 것: `stack.env`(인스턴스 UUID를 새로 채움)와 `secrets/`의 DB 암호, JWT 서명 키, S3 관리·앱 자격, 일회성 설정
비밀. 디렉터리는 0700, 파일은 0600이다. 모든 값을 새로 만들며 옛 58010 스택의 값을 쓰지 않는다. 이미 있는 파일은
덮어쓰지 않고 그대로 둔다. 비밀 값은 화면에 내지 않는다.
"""

import argparse
import os
import secrets
import sys
import uuid

from pathlib import Path

EXAMPLE = Path(__file__).with_name('stack.env.example')

SECRETS = {
    'db_password': lambda: secrets.token_urlsafe(32),
    'jwt_signing_key': lambda: secrets.token_urlsafe(48),
    's3_admin_access_key': lambda: secrets.token_hex(10).upper(),
    's3_admin_secret_key': lambda: secrets.token_hex(20),
    's3_app_access_key': lambda: secrets.token_hex(10).upper(),
    's3_app_secret_key': lambda: secrets.token_hex(20),
    # 32바이트 난수의 패딩 없는 base64url(43자).
    'setup_secret': lambda: secrets.token_urlsafe(32),
}


def _write_new(path: Path, content: str) -> bool:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, content.encode())
    finally:
        os.close(fd)
    return True


def _stack_env() -> str:
    lines = EXAMPLE.read_text(encoding='utf-8').splitlines()
    return ''.join(f'QW_INSTANCE_ID={uuid.uuid4()}\n' if line == 'QW_INSTANCE_ID=' else line + '\n' for line in lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='로컬 빈 스택 설정 디렉터리를 만든다.')
    parser.add_argument('--dir', type=Path, default=Path.home() / '.config' / 'qarness-web' / 'local')
    args = parser.parse_args(argv)

    root: Path = args.dir.expanduser()
    secret_dir = root / 'secrets'
    secret_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    secret_dir.chmod(0o700)

    created = [name for name, make in [('stack.env', _stack_env)] if _write_new(root / name, make())]
    created += [f'secrets/{name}' for name, make in SECRETS.items() if _write_new(secret_dir / name, make() + '\n')]
    print(f'설정 디렉터리: {root}')
    print('새로 만든 파일: ' + (', '.join(created) if created else '없음(모두 이미 있음)'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
