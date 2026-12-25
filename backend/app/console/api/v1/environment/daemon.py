from uuid import UUID

from fastapi import APIRouter, Depends, Request

from backend.app.console.api.authorized_writes import (
    ArchiveProfileWrite,
    CreateProfileWrite,
    ProviderChangeWrite,
    RevokeDeviceWrite,
    UpdateProfileWrite,
)
from backend.app.console.api.responses import console_errors
from backend.app.console.schema.environment import EnvironmentView
from backend.app.console.schema.profile_settings import ProfileSaved
from backend.app.console.service import device, environment, profile_settings
from backend.app.user.security.session import (
    AuthorizedWrite,
    CurrentActor,
    RequireOrigin,
    require_account_owner,
)
from backend.common.http import RequestId
from backend.database.db import CurrentReadSession, CurrentSessionFactory

router = APIRouter()

_WRITE_DEPENDENCIES = [Depends(require_account_owner), RequireOrigin]
_WRITE_ERRORS = console_errors(401, 403, 404, 409, 422, 503)


def _settings_request[Body](
    request: Request, command: AuthorizedWrite[tuple[Body, str]], request_id: RequestId
) -> tuple[profile_settings.SettingsRequest, Body]:
    body, key = command.body
    return (
        profile_settings.SettingsRequest(
            identity=command.actor.identity,
            operation=f'{request.method} {request.url.path}',
            key=key,
            request_id=request_id,
            review_dispatch_enabled=request.app.state.review_dispatch_enabled,
        ),
        body,
    )


@router.get('/me/daemon', responses=console_errors(401, 403, 409, 503), response_model_exclude_unset=True)
async def read_initial_environment(request: Request, actor: CurrentActor, db: CurrentReadSession) -> EnvironmentView:
    return await environment.read_environment(
        db, actor.account.id, review_dispatch_enabled=request.app.state.review_dispatch_enabled
    )


@router.post(
    '/me/daemon/revoke',
    dependencies=_WRITE_DEPENDENCIES,
    responses=console_errors(401, 403, 409, 422, 503),
    status_code=204,
)
async def revoke_device(
    request: Request, command: RevokeDeviceWrite, factory: CurrentSessionFactory, request_id: RequestId
) -> None:
    await device.revoke(
        command.actor.identity,
        factory,
        command.body,
        request_id,
        review_dispatch_enabled=request.app.state.review_dispatch_enabled,
        wake=request.app.state.control_connections.wake,
    )


@router.post('/me/daemon/profiles', dependencies=_WRITE_DEPENDENCIES, responses=_WRITE_ERRORS, status_code=201)
async def create_agent_profile(
    request: Request, command: CreateProfileWrite, factory: CurrentSessionFactory, request_id: RequestId
) -> ProfileSaved:
    settings_request, body = _settings_request(request, command, request_id)
    return await profile_settings.create_profile(factory, settings_request, body)


@router.put('/me/daemon/profiles/{profile_id}', dependencies=_WRITE_DEPENDENCIES, responses=_WRITE_ERRORS)
async def update_agent_profile(
    request: Request,
    profile_id: UUID,
    command: UpdateProfileWrite,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> ProfileSaved:
    settings_request, body = _settings_request(request, command, request_id)
    return await profile_settings.update_profile(factory, settings_request, profile_id, body)


@router.post(
    '/me/daemon/profiles/{profile_id}/archive',
    dependencies=_WRITE_DEPENDENCIES,
    responses=_WRITE_ERRORS,
    status_code=204,
)
async def archive_agent_profile(
    request: Request,
    profile_id: UUID,
    command: ArchiveProfileWrite,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> None:
    settings_request, body = _settings_request(request, command, request_id)
    await profile_settings.archive_profile(factory, settings_request, profile_id, body)


@router.put(
    '/me/daemon/providers/{provider}', dependencies=_WRITE_DEPENDENCIES, responses=_WRITE_ERRORS, status_code=204
)
async def change_provider_use(
    request: Request,
    provider: str,
    command: ProviderChangeWrite,
    factory: CurrentSessionFactory,
    request_id: RequestId,
) -> None:
    settings_request, body = _settings_request(request, command, request_id)
    await profile_settings.change_provider(factory, settings_request, provider, body)
