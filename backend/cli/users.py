import argparse
import asyncio
import getpass
import sys
import warnings

from typing import Never

from backend.app.system.service import installation
from backend.app.user import service as user_service
from backend.cli.reset_password import reset_password
from backend.core.installation import EntryState, database_state
from backend.database.db import async_db_session, async_engine, request_transaction
from backend.database.errors import DatabaseOperationError


class CommandParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # Argparse can echo unsupported arguments, including an accidentally pasted password.
        self.exit(2, 'Invalid command arguments. See qarness users create --help.\n')


def read_password() -> str:
    if not sys.stdin.isatty():
        line = sys.stdin.buffer.readline(user_service.PASSWORD_MAX_LENGTH * 4 + 2).decode('utf-8')
        return line.removesuffix('\r\n') if line.endswith('\r\n') else line.removesuffix('\n')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        value = getpass.getpass('Password: ')
        if getpass.getpass('Confirm password: ') != value:
            raise ValueError('Passwords differ')
        return value


async def create_admin(email: str, hashed_password: str) -> int:
    try:
        async with request_transaction(async_db_session) as db:
            async with asyncio.timeout(5):
                state = await database_state(db, lock=True)
                if state == EntryState.READY:
                    return 3
                if state != EntryState.ADMIN_REQUIRED:
                    return 1
                account_id = await user_service.add_human(
                    db, email=email, hashed_password=hashed_password, role='admin'
                )
                installation.record_admin_creation(db, account_id)
    except OSError, DatabaseOperationError, user_service.AccountEmailInUseError:
        return 1
    else:
        return 0
    finally:
        await async_engine.dispose()


def main() -> int:
    parser = CommandParser(prog='qarness')
    commands = parser.add_subparsers(required=True)
    users = commands.add_parser('users')
    user_commands = users.add_subparsers(dest='action', required=True)
    create = user_commands.add_parser('create')
    create.add_argument('--role', choices=('admin',), required=True)
    create.add_argument('--email', required=True)
    reset = user_commands.add_parser('reset-password')
    reset.add_argument('--email', required=True)
    args = parser.parse_args()
    if args.action == 'reset-password':
        return asyncio.run(reset_password(args.email))
    try:
        email, hashed_password = user_service.prepare_account(args.email, read_password())
    except EOFError, KeyboardInterrupt, ValueError, getpass.GetPassWarning:
        print('Invalid email or password input.', file=sys.stderr)
        return 2

    result = asyncio.run(create_admin(email, hashed_password))
    if result == 0:
        print('First administrator created.')
    elif result == 3:
        print('An administrator already exists.', file=sys.stderr)
    else:
        print('Installation is unavailable.', file=sys.stderr)
    return result
