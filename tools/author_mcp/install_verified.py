"""Install a verified author wheel and its hash-locked dependencies into an isolated environment."""

import argparse
import hashlib
import hmac
import shutil
import subprocess
import tempfile

from pathlib import Path


def _verify(path: Path, expected: str) -> None:
    with path.open('rb') as file:
        actual = hashlib.file_digest(file, 'sha256').hexdigest()
    if not expected.isascii() or not hmac.compare_digest(actual, expected.lower()):
        raise ValueError(f'SHA-256 mismatch for {path.name}')


def main() -> None:
    # Install the verified copies so replacing either source file cannot change what the installer reads.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', required=True, help='Python executable of the destination virtual environment.')
    parser.add_argument('--wheel', required=True, type=Path)
    parser.add_argument('--wheel-sha256', required=True)
    parser.add_argument('--lock', required=True, type=Path)
    parser.add_argument('--lock-sha256', required=True)
    args = parser.parse_args()
    if not args.wheel.name.startswith('qarness_author_mcp-') or not args.wheel.name.endswith('-py3-none-any.whl'):
        parser.exit(2, 'Expected a qarness_author_mcp universal wheel.\n')

    try:
        with tempfile.TemporaryDirectory(prefix='qarness-author-install-') as directory:
            root = Path(directory)
            lock = root / 'requirements.lock'
            wheel = root / args.wheel.name
            shutil.copyfile(args.lock, lock)
            shutil.copyfile(args.wheel, wheel)
            _verify(wheel, args.wheel_sha256)
            _verify(lock, args.lock_sha256)
            install = ['uv', 'pip', 'install', '--python', args.python]
            subprocess.run([*install, '--require-hashes', '--only-binary', ':all:', '-r', str(lock)], check=True)
            subprocess.run([*install, '--no-deps', str(wheel)], check=True)
    except ValueError as exc:
        parser.exit(2, f'{exc}\n')
    except FileNotFoundError:
        parser.exit(2, 'A required artifact or the installer is missing.\n')
    except (OSError, subprocess.CalledProcessError):
        parser.exit(1, 'Unable to install the verified author package.\n')


if __name__ == '__main__':
    main()
