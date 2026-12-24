"""One signed-in person and their registered PC, driven through the real console and PC control endpoints."""

import json

from collections.abc import Callable
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import yaml

from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import func, select

from backend.app.console.model.changes import Change
from backend.app.system.model import Audit, RequestReplay
from backend.app.user.model import AgentProfile, DaemonOwner, DaemonRegistration, ProviderPolicy
from tests.support.console_accounts import API, issue_session_headers
from tests.support.daemon_control import request_payload
from tests.support.daemon_pairing import START

if TYPE_CHECKING:
    from uuid import UUID

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

_FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
_BEAT = json.loads((_FIXTURES / 'daemon/session-heartbeat.json').read_text(encoding='utf-8'))
_STEPS = {step['id']: step for step in _BEAT['steps']}
_CONTRACT = yaml.safe_load((_FIXTURES / 'contracts/environment-contract.yaml').read_text(encoding='utf-8'))
VIEW = Draft202012Validator(
    {'$defs': _CONTRACT['$defs'], '$ref': '#/$defs/ConsoleView'}, format_checker=FormatChecker()
)
TOKEN = 'example-device-token'
PROFILES = f'{API}/me/daemon/profiles'
# The web's provider names and the ones the PC reports.
_DAEMON_PROVIDERS = {'claude': 'claude_code', 'codex': 'codex'}

type Edit = Callable[[dict[str, Any]], None]


def iso(moment: datetime) -> str:
    """Write a time as the PC sends it."""
    return moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def reported_provider(body: dict[str, Any], web_name: str) -> dict[str, Any]:
    """The heartbeat entry of one provider."""
    return next(item for item in body['providers'] if item['provider'] == _DAEMON_PROVIDERS[web_name])


def login_expired(web_name: str) -> Edit:
    """Report that the provider is no longer signed in."""

    def edit(body: dict[str, Any]) -> None:
        provider = reported_provider(body, web_name)
        provider['login'] = 'expired'
        for role in provider['roles']:
            role.update(ready=False, reason='login_expired')

    return edit


class Person:
    """One signed-in person, their PC and the console requests they send."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        sessions: async_sessionmaker[AsyncSession],
        owner_id: UUID,
        headers: dict[str, str],
        clock: list[datetime],
        token: str = TOKEN,
    ) -> None:
        self.client = client
        self.sessions = sessions
        self.owner_id = owner_id
        self.headers = headers
        self.clock = clock
        self.token = token
        # The registration the PC speaks for.
        self.device_id = 'D2'
        self.generation = 8
        self.session_id = ''
        self.sequence = 0

    async def _control(self, payload: dict[str, Any]) -> dict[str, Any]:
        response = await self.client.post(
            '/v1/control', json=payload, headers={'Authorization': f'Bearer {self.token}'}
        )
        assert response.status_code == 200, response.text
        assert response.json()['ok'] is True, response.text
        return response.json()['body']

    def _message(self, op: str, body: dict[str, Any]) -> dict[str, object]:
        return request_payload(
            op=op, body=body, request_id=str(uuid4()), device_id=self.device_id, device_epoch=self.generation
        )

    async def hello(self, **changes: object) -> None:
        body = _STEPS['hello']['request']['body'] | changes
        answer = await self._control(self._message('session.hello', body))
        self.session_id = answer['session_id']
        self.sequence = 0

    async def report(self, *edits: Edit, observed_at: datetime | None = None) -> None:
        """Send one heartbeat observed now, changed as the test needs."""
        stamp = iso(observed_at or self.clock[0])
        example = _STEPS['beat-1']
        body = json.loads(json.dumps(example['request']['body']).replace(example['at'], stamp))
        self.sequence += 1
        body['heartbeat_seq'] = self.sequence
        # The example keeps a Claude slot busy, which would turn every ready judgement into a wait.
        for usage in body['capacity']['providers']:
            usage['used'] = 0
        for edit in edits:
            edit(body)
        payload = self._message('session.heartbeat', body)
        await self._control(payload | {'session_id': self.session_id})

    async def reconcile(self, *held: dict[str, object]) -> dict[str, Any]:
        """Compare what the PC holds, which a new session does before it takes new work."""
        body = {'held_task_ids': [item['task_id'] for item in held], 'held': list(held)}
        return await self._control(self._message('tasks.reconcile', body) | {'session_id': self.session_id})

    async def connect(self, *edits: Edit) -> None:
        await self.hello()
        await self.report(*edits)
        await self.reconcile()

    async def view(self) -> dict[str, Any]:
        response = await self.client.get(f'{API}/me/daemon', headers=self.headers)
        assert response.status_code == 200, response.text
        VIEW.validate(response.json())
        return response.json()

    async def profile(self, kind: str) -> dict[str, Any]:
        return next(item for item in (await self.view())['profiles'] if item['kind'] == kind)

    async def write(self, method: str, url: str, body: dict[str, Any], *, key: str | None = None) -> httpx.Response:
        return await self.client.request(
            method,
            url,
            json={'deviceId': 'D2', 'generation': 8} | body,
            headers=self.headers | {'Idempotency-Key': key or str(uuid4())},
        )

    async def create(self, value: dict[str, Any], *, key: str | None = None) -> httpx.Response:
        return await self.write('POST', PROFILES, {'value': value}, key=key)

    async def save(
        self, profile_id: str, expected: int, value: dict[str, Any], *, key: str | None = None, **body: Any
    ) -> httpx.Response:
        sent = {'expectedRevision': expected, 'value': value} | body
        return await self.write('PUT', f'{PROFILES}/{profile_id}', sent, key=key)

    async def save_default(self, kind: str, value: dict[str, Any], *, expected: int = 0) -> httpx.Response:
        return await self.save((await self.profile(kind))['profileId'], expected, value)

    async def archive(self, profile_id: str, expected: int, *, key: str | None = None) -> httpx.Response:
        return await self.write('POST', f'{PROFILES}/{profile_id}/archive', {'expectedRevision': expected}, key=key)

    async def switch(
        self, provider: str, expected: int, *, enabled: bool, key: str | None = None, **body: Any
    ) -> httpx.Response:
        sent = {'expectedRevision': expected, 'enabled': enabled} | body
        return await self.write('PUT', f'{API}/me/daemon/providers/{provider}', sent, key=key)

    async def recorded(self) -> tuple[list[str], int]:
        """The change signals and the number of saved-setting audit records."""
        async with self.sessions() as db:
            changes = list(await db.scalars(select(Change.type).where(Change.id == self.owner_id).order_by(Change.seq)))
            audits = list(await db.scalars(select(Audit).where(Audit.event == 'defaults_saved')))
        return changes, len(audits)

    async def stored(self) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], int]:
        """Everything a settings write may change."""
        async with self.sessions() as db:
            profiles = await db.scalars(select(AgentProfile).order_by(AgentProfile.id))
            policies = await db.scalars(select(ProviderPolicy).order_by(ProviderPolicy.provider))
            answers = await db.scalar(select(func.count()).select_from(RequestReplay)) or 0
            return (
                [(row.id, row.revision, row.provider, row.model, row.name, row.archived_at) for row in profiles],
                [(row.provider, row.revision, row.enabled) for row in policies],
                answers,
            )


async def with_pc(
    client: httpx.AsyncClient,
    sessions: async_sessionmaker[AsyncSession],
    owner_id: UUID,
    clock: list[datetime],
    token: str = TOKEN,
) -> Person:
    """Register a PC for the account and sign the person in."""
    async with sessions.begin() as db:
        (await db.get_one(DaemonOwner, owner_id)).last_epoch = 8
        db.add(
            DaemonRegistration(
                owner_id=owner_id,
                epoch=8,
                device_id='D2',
                device_name='모의 · Desk 2',
                os='macos',
                arch='arm64',
                approved_at=START,
                credential_hash=sha256(token.encode()).digest(),
                credential_expires_at=START + timedelta(days=30),
            )
        )
    headers = await issue_session_headers(sessions, owner_id)
    return Person(client, sessions, owner_id, headers, clock, token)
