import re

from dataclasses import dataclass
from datetime import datetime  # ruff:ignore[typing-only-standard-library-import]
from hashlib import sha256
from ipaddress import ip_address
from typing import Literal
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

_DNS_PART = r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?'
_URL = re.compile(
    rf'https://(?P<host>{_DNS_PART}(?:\.{_DNS_PART})+)(?::(?P<port>[0-9]{{1,5}}))?(?P<path>/[a-zA-Z0-9/._~+\-]*)?'
)


@dataclass(frozen=True, slots=True)
class GuideSetting:
    url: str | None = None
    host: str | None = None
    rejected: bool = False

    @property
    def fingerprint(self) -> str | None:
        return sha256(self.url.encode('ascii')).hexdigest() if self.url is not None else None


@dataclass(frozen=True, slots=True)
class GuideDeployment:
    instance_id: str
    request_id: UUID
    at: datetime
    operator: str | None
    previous_fingerprint: str | None
    fingerprint: str | None
    outcome: Literal['success', 'rejected']


def parse_install_guide(raw: str | None) -> GuideSetting:
    if raw is None:
        return GuideSetting()
    match = _URL.fullmatch(raw) if len(raw) <= 2048 else None
    if match is None:
        return GuideSetting(rejected=True)
    host, port, path = match.group('host', 'port', 'path')
    if len(host) > 253 or host.rsplit('.', 1)[-1].isdigit() or (port is not None and not 1 <= int(port) <= 65535):
        return GuideSetting(rejected=True)
    if (
        host.lower().endswith(('.internal', '.local', '.localhost', '.home.arpa', '.lan'))
        or host.lower() == 'home.arpa'
    ):
        return GuideSetting(rejected=True)
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        return GuideSetting(rejected=True)
    if path and ('//' in path or any(segment in {'.', '..'} for segment in path.split('/'))):
        return GuideSetting(rejected=True)
    return GuideSetting(raw, host)
