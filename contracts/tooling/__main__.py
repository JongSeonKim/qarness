"""대몬 계약 묶음 명령.

uv run python -m contracts.tooling import-vault --vault <볼트 경로> --commit aa6b88e  # 로컬 전용
uv run python -m contracts.tooling generate     # contracts/source 사본에서 묶음을 다시 만든다
uv run python -m contracts.tooling check        # 묶음 전체 검사(CI contract 작업)
uv run python -m contracts.tooling build --out dist   # 결정적 tar.gz와 digest
"""

import argparse
import json
import sys

from pathlib import Path

from contracts.tooling.bundle import ARCHIVE_NAME, build_archive, check, contract_sha256, write_all
from contracts.tooling.common import BUNDLE_DIR, sha256_hex
from contracts.tooling.vault import Source, import_vault


def main() -> int:
    parser = argparse.ArgumentParser(prog='python -m contracts.tooling', description='대몬 계약 묶음 도구')
    parser.add_argument('--bundle', type=Path, default=BUNDLE_DIR)
    commands = parser.add_subparsers(dest='command', required=True)
    vault = commands.add_parser('import-vault', help='볼트 커밋의 설계 계약을 contracts/source로 옮긴다(로컬 전용)')
    vault.add_argument('--vault', type=Path, required=True)
    vault.add_argument('--commit', required=True)
    commands.add_parser('generate', help='contracts/source 사본에서 묶음 파일, SHA256SUMS, 릴리스 예시를 쓴다')
    commands.add_parser('check', help='SHA256SUMS·재생성 일치·릴리스 예시·벡터·결정적 tar를 검사한다')
    build = commands.add_parser('build', help='결정적 tar.gz를 만든다')
    build.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()

    if args.command == 'import-vault':
        import_vault(args.vault, args.commit)
        print(f'contracts/source를 볼트 {args.commit}에서 옮겼습니다')
        return 0
    if args.command == 'generate':
        print(f'contract_sha256 {write_all(args.bundle, Source())}')
        return 0
    if args.command == 'check':
        report = check(args.bundle)
        for problem in report.problems:
            print(problem, file=sys.stderr)
        print(
            json.dumps(
                {'contract_sha256': report.contract_sha256, 'vectors': dict(sorted(report.counts.items()))}, indent=2
            )
        )
        print(f'contract check: {len(report.problems)} problem(s)')
        return 1 if report.problems else 0
    archive = build_archive(args.bundle)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / ARCHIVE_NAME).write_bytes(archive)
    print(f'contract_sha256 {contract_sha256(args.bundle)}')
    print(f'archive_sha256 {sha256_hex(archive)}  {ARCHIVE_NAME}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
