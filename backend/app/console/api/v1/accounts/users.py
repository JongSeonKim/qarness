from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError

from backend.app.console import service
from backend.app.console.api.v1.accounts.contract import AccountRoute, account_errors
from backend.app.console.api.v1.accounts.security import (
    principal_for,
    request_id,
    require_account_header,
    require_origin,
)
from backend.app.console.schema import CreateUser, ReissuePassword, TemporaryPassword, User
from backend.app.system.service import record_account_event
from backend.app.user.service.accounts import list_humans, lock_accounts
from backend.app.user.service.passwords import new_temporary
from backend.common.exception.contract_failure import ContractFailureError
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter(route_class=AccountRoute)


@router.get('/users', responses=account_errors(401, 403, 409, 503))
async def list_console_users(request: Request, db: CurrentReadSession) -> list[User]:
    principal = await principal_for(request, db)
    await service.require_user_manager(db, principal)
    return [
        User(
            user_id=account.id,
            email=account.email_norm,
            role='admin' if role == 'admin' else 'user',
            status='active' if account.status == 'active' else 'disabled',
            must_change_password=account.must_change_password,
            expires_at=account.temporary_password_expires_at,
            version=account.session_epoch,
        )
        for account, role in await list_humans(db)
        if account.email_norm is not None
    ]


@router.post(
    '/users',
    status_code=201,
    dependencies=[Depends(require_origin)],
    responses=account_errors(401, 403, 404, 409, 422, 503),
)
async def create_console_user(request: Request, body: CreateUser, sessions: CurrentSessionFactory) -> TemporaryPassword:
    actor_id = await _authorize_manager(request, sessions)
    temporary, hashed = await new_temporary()
    event_id = request_id()
    try:
        async with sessions.begin() as db:
            actor = await principal_for(request, db, lock=True)
            await service.require_user_manager(db, actor)
            return await service.create_user(
                db,
                email=body.email,
                projects=body.project_ids,
                temporary=temporary,
                hashed=hashed,
                actor_id=actor_id,
                request_id=event_id,
            )
    except IntegrityError as exc:
        driver_error = getattr(exc.orig, '__cause__', None)
        if getattr(driver_error, 'constraint_name', None) != 'account_email_norm_key':
            raise
        async with sessions.begin() as db:
            record_account_event(
                db,
                request_id=event_id,
                source='s13',
                event='user_created',
                actor_id=actor_id,
                reason_code='EMAIL_IN_USE',
                outcome='rejected',
            )
        raise ContractFailureError('EMAIL_IN_USE') from None
    except ContractFailureError as exc:
        async with sessions.begin() as db:
            record_account_event(
                db,
                request_id=event_id,
                source='s13',
                event='user_created',
                actor_id=actor_id,
                reason_code=exc.code,
                outcome='rejected',
            )
        raise


@router.post(
    '/users/{user_id}/temporary-password',
    dependencies=[Depends(require_origin)],
    responses=account_errors(401, 403, 404, 409, 422, 503),
)
async def reissue_console_password(
    request: Request, user_id: UUID, body: ReissuePassword, sessions: CurrentSessionFactory
) -> TemporaryPassword:
    actor_id = await _authorize_manager(request, sessions)
    event_id = request_id()
    temporary, hashed = await new_temporary()
    try:
        async with sessions.begin() as db:
            locked = await lock_accounts(db, [actor_id, user_id])
            actor = await principal_for(request, db)
            await service.require_user_manager(db, actor)
            return await service.reissue_password(
                db,
                user_id,
                locked,
                actor_id=actor_id,
                version=body.expected_version,
                temporary=temporary,
                hashed=hashed,
                request_id=event_id,
            )
    except ContractFailureError as exc:
        async with sessions.begin() as db:
            record_account_event(
                db,
                request_id=event_id,
                source='s13',
                event='password_reset_admin',
                actor_id=actor_id,
                subject_id=user_id,
                reason_code=exc.code,
                outcome='rejected',
            )
        raise


async def _authorize_manager(request: Request, sessions: CurrentSessionFactory) -> UUID:
    async with sessions() as db:
        actor = await principal_for(request, db)
        require_account_header(request, actor.account.id)
        await service.require_user_manager(db, actor)
        return actor.account.id
