"""빈 스택을 초기화한다. Compose `init` 서비스가 API와 같은 이미지로 실행한다.

    python -m backend.scripts.init_stack --setup-secret-file /run/secrets/qw_setup_secret
    python -m backend.scripts.init_stack --setup-secret-file <새 비밀 파일> --replace-setup-secret

한 트랜잭션과 advisory lock 아래에서 다음을 차례로 한다. 어느 단계든 실패하면 아무것도 커밋하지 않는다.

1. DB를 미리 검사한다. `alembic_version` 없이 테이블이 있거나, 이 저장소 이력에 없는 revision이 있으면
   다른 스택이나 알 수 없는 DB로 보고 중단한다.
2. Alembic head까지 올린다.
3. 역할·권한 시드를 멱등으로 적재한다.
4. 설치 행을 `FOR UPDATE`로 잠그고 처리한다.
   - 행이 없으면 비밀 파일을 읽어 SHA-256 digest만 저장하고 `pending`으로 만든다(감사 `setup.secret_installed`).
   - `pending`이면 기존 digest를 그대로 둔다. `closed`면 비밀 파일을 읽지 않는다. 다시 열지 않는다.
   - instance_id가 설정과 다르면 중단한다.
5. `--replace-setup-secret`: `pending`이고 계정이 0건일 때만 digest를 새 비밀로 바꾼다(감사
   `setup.secret_replaced`). 그 밖에는 실패 코드로 끝난다.

비밀 원문은 DB, 로그, 감사에 남기지 않는다.

종료 코드: 0 성공, 2 사용법 오류, 3 다른 DB, 4 instance_id 불일치, 5 비밀 파일 오류, 6 비밀 교체 거절, 1 그 밖의 오류.
"""

import argparse
import asyncio
import logging
import sys

from enum import IntEnum, StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.system.domain.installation import (
    InstallationState,
    SetupSecretFormatError,
    decode_setup_secret,
    setup_digest,
)
from backend.app.system.service import installation_service
from backend.app.user.service import account_service, rbac_service
from backend.core.conf import SecretFileError, Settings, get_settings, read_secret_file
from backend.database.db import create_engine
from backend.database.migrations import current_revisions, known_revisions, upgrade_to_head

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection

log = logging.getLogger('init_stack')

# 초기화 명령끼리 겹치지 않게 하는 advisory lock 키. 이 저장소의 초기화만 쓴다.
INIT_LOCK_KEY = 0x71770001


class ExitCode(IntEnum):
    ok = 0
    error = 1
    usage = 2
    foreign_database = 3
    instance_mismatch = 4
    secret_file = 5
    replace_refused = 6


class InitError(Exception):
    exit_code: ExitCode = ExitCode.error


class ForeignDatabaseError(InitError):
    exit_code = ExitCode.foreign_database


class InstanceMismatchError(InitError):
    exit_code = ExitCode.instance_mismatch


class SecretFileInvalidError(InitError):
    exit_code = ExitCode.secret_file


class ReplaceRefusedError(InitError):
    exit_code = ExitCode.replace_refused


class Outcome(StrEnum):
    installed = 'installed'
    pending = 'pending'
    closed = 'closed'
    replaced = 'replaced'


_USER_TABLES = text(r"""
    SELECT n.nspname || '.' || c.relname
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname NOT LIKE 'pg\_%'
""")


async def precheck(session: AsyncSession) -> None:
    """빈 DB이거나 이 저장소의 Alembic 이력을 가진 DB일 때만 통과한다. 아무것도 쓰지 않는다."""
    tables = set((await session.scalars(_USER_TABLES)).all())
    if not tables:
        return
    revisions = await current_revisions(session)
    if not revisions:
        raise ForeignDatabaseError(f'Alembic 이력 없이 테이블이 {len(tables)}개 있습니다. 이 스택의 DB가 아닙니다.')
    unknown = sorted(set(revisions) - known_revisions())
    if unknown:
        raise ForeignDatabaseError(f'이 저장소 이력에 없는 revision이 있습니다: {", ".join(unknown)}')


def _load_digest(path: Path | None) -> bytes:
    if path is None:
        raise SecretFileInvalidError('설정 비밀 파일(--setup-secret-file)이 필요합니다')
    try:
        raw = decode_setup_secret(read_secret_file(path, 'setup secret').get_secret_value())
    except (SecretFileError, SetupSecretFormatError) as exc:
        raise SecretFileInvalidError(str(exc)) from None
    return setup_digest(raw)


async def _settle_installation(
    session: AsyncSession, settings: Settings, *, secret_file: Path | None, replace: bool
) -> Outcome:
    installation = await installation_service.lock(session)
    if installation is None:
        if replace:
            raise ReplaceRefusedError('설치 행이 없어 바꿀 설정 비밀이 없습니다')
        digest = _load_digest(secret_file)
        await installation_service.install(session, instance_id=settings.INSTANCE_ID, digest=digest)
        return Outcome.installed
    if installation.instance_id != settings.INSTANCE_ID:
        raise InstanceMismatchError('DB의 instance_id가 설정의 INSTANCE_ID와 다릅니다. 다른 스택의 DB입니다.')
    if replace:
        if installation.state != InstallationState.pending:
            raise ReplaceRefusedError('초기 설정을 이미 마쳤으므로 설정 비밀을 바꿀 수 없습니다')
        if await account_service.count(session):
            raise ReplaceRefusedError('계정이 있으므로 설정 비밀을 바꿀 수 없습니다')
        await installation_service.replace_digest(session, installation, digest=_load_digest(secret_file))
        return Outcome.replaced
    return Outcome.pending if installation.state == InstallationState.pending else Outcome.closed


async def _run(connection: AsyncConnection, settings: Settings, *, secret_file: Path | None, replace: bool) -> Outcome:
    await connection.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': INIT_LOCK_KEY})
    async with AsyncSession(bind=connection) as session:
        await precheck(session)
    await upgrade_to_head(connection)
    async with AsyncSession(bind=connection) as session:
        await rbac_service.seed(session)
        outcome = await _settle_installation(session, settings, secret_file=secret_file, replace=replace)
        await session.flush()
    return outcome


async def init_stack(settings: Settings, *, secret_file: Path | None, replace: bool = False) -> Outcome:
    """초기화를 한 트랜잭션으로 실행한다. 실패하면 InitError나 DB 오류를 내고 아무것도 커밋하지 않는다."""
    engine = create_engine(settings, pooled=False)
    try:
        async with engine.connect() as connection, connection.begin():
            return await _run(connection, settings, secret_file=secret_file, replace=replace)
    finally:
        await engine.dispose()


_MESSAGES = {
    Outcome.installed: '스키마와 시드를 적재하고 설정 비밀 digest를 저장했습니다. /setup에서 첫 관리자를 만드세요.',
    Outcome.pending: '초기 설정을 기다리는 중입니다. 저장된 설정 비밀을 그대로 둡니다.',
    Outcome.closed: '초기 설정을 이미 마쳤습니다. 설정 비밀 파일은 쓰지 않습니다.',
    Outcome.replaced: '설정 비밀 digest를 새 비밀로 바꿨습니다.',
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='init_stack', description='빈 스택의 스키마, 시드, 설치 행을 준비한다.')
    parser.add_argument('--setup-secret-file', type=Path, help='일회성 설정 비밀 파일(첫 초기화와 교체에 필요)')
    parser.add_argument(
        '--replace-setup-secret',
        action='store_true',
        help='비밀을 잃어버렸을 때: 설정 전이고 계정이 없을 때만 새 비밀로 바꾼다',
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')

    try:
        settings = get_settings()
    except (ValidationError, ValueError) as exc:
        log.error('설정이 올바르지 않습니다: %s', exc)
        return ExitCode.usage
    try:
        outcome = asyncio.run(
            init_stack(settings, secret_file=args.setup_secret_file, replace=args.replace_setup_secret),
        )
    except InitError as exc:
        log.error('초기화를 중단했습니다. 아무것도 쓰지 않았습니다: %s', exc)
        return exc.exit_code
    except (SQLAlchemyError, OSError) as exc:
        log.error('DB 작업에 실패했습니다. 아무것도 커밋하지 않았습니다: %s', type(exc).__name__)
        return ExitCode.error
    log.info(_MESSAGES[outcome])
    return ExitCode.ok


if __name__ == '__main__':
    sys.exit(main())
