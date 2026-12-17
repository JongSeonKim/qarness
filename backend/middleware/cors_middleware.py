"""Credentialed CORS options shared by middleware and exception handlers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.datastructures import Headers
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import get_route_path

from backend.core.conf import settings
from backend.middleware.entry_gate_middleware import is_api_path

if TYPE_CHECKING:
    from starlette.types import Receive, Scope, Send

    from backend.core.conf import Settings


@dataclass(frozen=True, slots=True)
class CorsPolicy:
    """Starlette CORS options for the application."""

    allow_origins: tuple[str, ...]
    allow_credentials: bool
    allow_methods: tuple[str, ...]
    allow_headers: tuple[str, ...]
    expose_headers: tuple[str, ...]


def select_cors_policy(*, settings_obj: Settings = settings) -> CorsPolicy:
    """Select the CORS policy shared by middleware and exception responses."""
    return CorsPolicy(
        allow_origins=tuple(settings_obj.CORS_ALLOWED_ORIGINS),
        allow_credentials=True,
        allow_methods=('*',),
        allow_headers=('*',),
        expose_headers=tuple(settings_obj.CORS_EXPOSE_HEADERS),
    )


def cors_options(policy: CorsPolicy) -> dict[str, Any]:
    """Convert a selected policy to Starlette CORSMiddleware options."""
    return {
        'allow_origins': list(policy.allow_origins),
        'allow_credentials': policy.allow_credentials,
        'allow_methods': list(policy.allow_methods),
        'allow_headers': list(policy.allow_headers),
        'expose_headers': list(policy.expose_headers),
    }


class EntryAwareCORSMiddleware(CORSMiddleware):
    """Apply CORS to API preflights after the same entry checks as other API methods."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'http' and scope['method'] == 'OPTIONS' and is_api_path(get_route_path(scope)):
            headers = Headers(scope=scope)
            if 'origin' in headers and 'access-control-request-method' in headers:
                scope['entry_preflight_response'] = self.preflight_response(request_headers=headers)
                await self.simple_response(scope, receive, send, request_headers=headers)
                return
        await super().__call__(scope, receive, send)
