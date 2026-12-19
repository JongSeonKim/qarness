import asyncio
import sys

from dataclasses import dataclass, field
from uuid import UUID, uuid4

from backend.app.system.service import audit
from backend.app.user.service import accounts, bootstrap, passwords, sessions
from backend.core.entry_gate import EntryState, database_state
from backend.database.db import async_db_session, async_engine, open_request_session, request_transaction
from backend.database.errors import DatabaseOperationError

_EVENT = 'password_reset_cli'


@dataclass(frozen=True, slots=True)
class ResetResult:
    code: int
    reason: str
    subject_id: UUID | None = None
    secret: str | None = field(default=None, repr=False)


async def _record_rejected(request_id: UUID, result: ResetResult, *, outcome: str = 'rejected') -> None:
    async with request_transaction(async_db_session) as db:
        audit.record_account_event(
            db,
            request_id=request_id,
            event=_EVENT,
            source='server_cli',
            actor_role=None,
            subject_id=result.subject_id,
            reason_code=result.reason,
            outcome=outcome,
        )


async def _read_target(email: str) -> accounts.AccountIdentity | ResetResult:
    async with open_request_session(async_db_session) as db:
        if await database_state(db) == EntryState.UNAVAILABLE:
            return ResetResult(1, 'UNAVAILABLE')
        account = await accounts.find_human(db, email)
        if account is None or not await accounts.is_web_account(db, account.id):
            return ResetResult(3, 'NOT_FOUND')
        if account.status != 'active':
            return ResetResult(4, 'ACCOUNT_DISABLED', account.id)
        return accounts.AccountIdentity(account.id, email, account.session_epoch)


async def _reissue(identity: accounts.AccountIdentity, request_id: UUID) -> ResetResult:
    secret, hashed = await passwords.new_temporary()
    try:
        async with request_transaction(async_db_session) as db:
            target = (await accounts.lock_accounts(db, [identity.id], nowait=True)).get(identity.id)
            if target is None or not await accounts.is_web_account(db, identity.id):
                return ResetResult(5, 'STALE_REVISION', identity.id)
            if target.status != 'active':
                return ResetResult(4, 'ACCOUNT_DISABLED', target.id)
            if (target.email_norm, target.session_epoch) != (identity.email, identity.epoch):
                return ResetResult(5, 'STALE_REVISION', target.id)
            await accounts.reset_temporary(db, target.id, hashed=hashed, now=sessions.now_utc())
            audit.record_account_event(
                db,
                request_id=request_id,
                event=_EVENT,
                source='server_cli',
                actor_role=None,
                subject_id=target.id,
            )
        return ResetResult(0, 'RESET', identity.id, secret)
    except accounts.AccountLockBusyError:
        return ResetResult(5, 'LOCK_BUSY', identity.id)


async def reset_password(email: str) -> int:
    request_id = uuid4()
    try:
        try:
            normalized = bootstrap.normalize_human_email(email)
        except ValueError:
            result = ResetResult(2, 'INVALID_PAYLOAD')
        else:
            result = await _reset_from_terminal(normalized, request_id)

        if result.code in (2, 3, 4, 5, 6):
            await _record_rejected(request_id, result)
        if result.secret is not None:
            try:
                print(result.secret, file=sys.stdout, flush=True)
            except OSError:
                result = ResetResult(7, 'OUTPUT_FAILED', result.subject_id)
                try:
                    await _record_rejected(request_id, result, outcome='delivery_failed')
                except OSError, DatabaseOperationError:
                    print(f'{request_id} AUDIT_UNAVAILABLE', file=sys.stderr)
    except OSError, DatabaseOperationError:
        result = ResetResult(1, 'UNAVAILABLE')
    finally:
        await async_engine.dispose()

    print(f'{request_id} {result.reason}', file=sys.stderr)
    return result.code


async def _reset_from_terminal(email: str, request_id: UUID) -> ResetResult:
    if not sys.stdout.isatty():
        return ResetResult(6, 'TTY_REQUIRED')
    try:
        async with asyncio.timeout(5):
            target = await _read_target(email)
            if isinstance(target, ResetResult):
                return target
            return await _reissue(target, request_id)
    except TimeoutError:
        return ResetResult(1, 'UNAVAILABLE')
