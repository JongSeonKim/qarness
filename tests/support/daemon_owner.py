"""One signed-in person and the PCs and connection requests they approve."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import func, select

from backend.app.console.model.changes import Change
from backend.app.system.model import Audit
from backend.app.user.domain import daemon as daemon_domain
from backend.app.user.model import DaemonRegistration
from tests.support.console_accounts import API, issue_session_headers
from tests.support.daemon_control import request_payload
from tests.support.daemon_pairing import authorize, prepare_payload, read_cookie, token_form

if TYPE_CHECKING:
    from collections.abc import Mapping

    import httpx

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

HELLO = {
    'daemon_version': '0.1.0+mock',
    'capabilities': ['exec'],
    'isolation': {'mode': 'process', 'ready': True, 'reason': None},
    'providers': [],
    'observed_at': '2026-12-23T01:00:00.000Z',
}


@dataclass
class Request:
    """A connection request the person has approved but the PC has not exchanged."""

    pairing_id: str
    device_id: str
    form: dict[str, str]
    prompt: dict[str, Any]


@dataclass
class Pc:
    device_id: str
    token: str
    epoch: int
    controller_id: str
    account_ref: str
    pairing_id: str
    session_id: str = field(default='')


class Owner:
    """One signed-in person and the PCs that ask to connect to their account."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        sessions: async_sessionmaker[AsyncSession],
        owner_id: UUID,
        clock: list[datetime],
    ) -> None:
        self.client = client
        self.sessions = sessions
        self.owner_id = owner_id
        self.clock = clock
        self.headers: dict[str, str] = {}

    async def sign_in(self) -> None:
        self.headers = await issue_session_headers(self.sessions, self.owner_id)

    async def prepare(
        self, device_id: str, intent: str, *, login_method: str = 'browser', resumes: Pc | None = None
    ) -> str:
        # Time moves forward, and an approval still open stays within the minute its code lives.
        self.clock[0] += timedelta(seconds=1)
        payload = prepare_payload(
            observed_at=self.clock[0], device_id=device_id, intent=intent, login_method=login_method
        )
        if resumes is not None:
            payload['known_registration'] = {
                'controller_id': resumes.controller_id,
                'account_ref': resumes.account_ref,
                'device_epoch': resumes.epoch,
            }
        response = await self.client.post('/v1/registrations/prepare', json=payload)
        assert response.status_code == 201, response.text
        return response.json()['registration_request_id']

    async def pairing(self, pairing_id: str) -> dict[str, Any]:
        response = await self.client.get(f'{API}/daemon/pairings/{pairing_id}', headers=read_cookie(self.headers))
        assert response.status_code == 200, response.text
        return response.json()

    async def approve(self, device_id: str, intent: str, *, resumes: Pc | None = None) -> Request:
        pairing_id = await self.prepare(device_id, intent, resumes=resumes)
        assert (await authorize(self.client, pairing_id)).status_code == 303
        return await self.confirm(pairing_id, device_id)

    async def confirm(self, pairing_id: str, device_id: str) -> Request:
        prompt = await self.pairing(pairing_id)
        approved = await self.client.post(
            f'{API}/daemon/pairings/{pairing_id}/approve',
            headers=self.headers,
            json={'expectedGeneration': prompt['generation']},
        )
        assert approved.status_code == 200, approved.text
        return Request(pairing_id, device_id, token_form(approved.json()['callback']['fields']['code']), prompt)

    async def token(self, request: Request) -> httpx.Response:
        return await self.client.post('/v1/auth/token', data=request.form)

    async def exchange(self, request: Request) -> Pc:
        response = await self.token(request)
        assert response.status_code == 200, response.text
        issued = response.json()
        return Pc(
            device_id=request.device_id,
            token=issued['access_token'],
            epoch=issued['device_epoch'],
            controller_id=issued['controller_id'],
            account_ref=issued['account_ref'],
            pairing_id=request.pairing_id,
        )

    async def connect(self, device_id: str, intent: str = 'register') -> Pc:
        return await self.exchange(await self.approve(device_id, intent))

    async def send(self, pc: Pc, op: str, body: Mapping[str, object]) -> dict[str, Any]:
        payload = request_payload(
            op=op,
            body=dict(body),
            request_id=str(uuid4()),
            device_id=pc.device_id,
            device_epoch=pc.epoch,
            session_id=pc.session_id if op != 'session.hello' else None,
        )
        response = await self.client.post('/v1/control', json=payload, headers={'Authorization': f'Bearer {pc.token}'})
        assert response.status_code == 200, response.text
        return response.json()

    async def hello(self, pc: Pc) -> None:
        answer = await self.send(pc, 'session.hello', HELLO)
        assert answer['ok'] is True, answer
        pc.session_id = answer['body']['session_id']

    async def assert_stale(self, pc: Pc) -> None:
        stored = await self.registrations()
        for op, body in (('session.hello', HELLO), ('tasks.claim', {'limit': 1, 'held_task_ids': [], 'held': []})):
            answer = await self.send(pc, op, body)
            assert answer['error'] == {'code': 'stale_epoch', 'retryable': False}
        assert await self.registrations() == stored

    async def view(self) -> dict[str, Any]:
        response = await self.client.get(f'{API}/me/daemon', headers=self.headers)
        assert response.status_code == 200, response.text
        return response.json()

    async def revoke(self, device_id: str, generation: int, *, headers: dict[str, str] | None = None) -> httpx.Response:
        return await self.client.post(
            f'{API}/me/daemon/revoke',
            headers=self.headers if headers is None else headers,
            json={'deviceId': device_id, 'expectedGeneration': generation},
        )

    async def registrations(self) -> list[tuple[int, str, str | None, datetime | None]]:
        async with self.sessions() as db:
            rows = await db.scalars(
                select(DaemonRegistration)
                .where(DaemonRegistration.owner_id == self.owner_id)
                .order_by(DaemonRegistration.epoch)
            )
            return [(row.epoch, row.device_id, row.retire_reason, row.first_hello_at) for row in rows]

    async def retirements(self) -> list[tuple[int, str, str | None]]:
        return [(epoch, device, reason) for epoch, device, reason, _ in await self.registrations()]

    async def audits(self) -> list[tuple[str, UUID | None]]:
        async with self.sessions() as db:
            rows = await db.scalars(select(Audit).where(Audit.event.like('daemon_%')).order_by(Audit.at))
            return [(row.event, row.subject_id) for row in rows]

    async def signals(self) -> int:
        async with self.sessions() as db:
            count = await db.scalar(
                select(func.count())
                .select_from(Change)
                .where(Change.id == self.owner_id, Change.type == 'daemon.readiness_changed')
            )
            return count or 0

    def subject(self, device_id: str) -> UUID:
        return daemon_domain.device_subject_id(self.owner_id, device_id)
