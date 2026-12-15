"""Credentialed CORS options shared by middleware and exception handlers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.core.conf import settings

if TYPE_CHECKING:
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
