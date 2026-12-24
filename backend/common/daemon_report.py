"""What one PC last reported, shared by the feature that stores it and the one that judges it."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True, slots=True)
class ReportedModel:
    id: str
    roles: tuple[str, ...]
    efforts: tuple[str, ...]
    default_effort: str | None


@dataclass(frozen=True, slots=True)
class ReportedRole:
    role: str
    ready: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class ReportedProvider:
    provider: str
    installed: bool
    version: str | None
    login: str
    observed_at: datetime
    reason: str | None
    models: tuple[ReportedModel, ...]
    roles: tuple[ReportedRole, ...]


@dataclass(frozen=True, slots=True)
class Usage:
    used: int
    limit: int


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    provider: str
    used: int
    limit: int


@dataclass(frozen=True, slots=True)
class ReportedCapacity:
    pc: Usage
    providers: tuple[ProviderUsage, ...]


@dataclass(frozen=True, slots=True)
class HeartbeatReport:
    heartbeat_seq: int
    observed_at: datetime
    isolation_ready: bool
    isolation_reason: str | None
    isolation_observed_at: datetime
    providers: tuple[ReportedProvider, ...]
    capacity: ReportedCapacity
