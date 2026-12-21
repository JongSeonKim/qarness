"""Opt-in tests for the built wheel in a clean environment and a TLS controller."""

import asyncio
import contextlib
import fcntl
import json
import os
import pty
import shutil
import socket
import ssl
import subprocess
import sys
import termios
import uuid

from collections.abc import AsyncIterator, Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from select import select as select_terminal
from typing import Any
from urllib.parse import unquote_to_bytes
from uuid import UUID

import httpx
import pytest
import uvicorn
import yaml

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.catalog.service import categories, projects, test_cases, tools
from backend.app.proposal.model import Proposal
from backend.app.user.model import AccountProject
from backend.app.user.service import add_human
from backend.core import registrar
from tests.support.console_accounts import API, client_for_console, issue_session_headers

pytestmark = pytest.mark.integration
_ROOT = Path(__file__).resolve().parents[1]
_API = '/api/v1/author/tools/'
_MAX_BODY = 1024 * 1024
_ENV_LEAK = b'Author key found in process environment.'


@dataclass(frozen=True)
class Artifacts:
    wheel: Path
    lock: Path
    wheel_hash: str
    lock_hash: str

    def command(self, python: Path) -> list[str]:
        return [
            sys.executable,
            str(_ROOT / 'install_verified.py'),
            '--python',
            str(python),
            '--wheel',
            str(self.wheel),
            '--wheel-sha256',
            self.wheel_hash,
            '--lock',
            str(self.lock),
            '--lock-sha256',
            self.lock_hash,
        ]


@pytest.fixture(scope='session')
def wheel_workspace(tmp_path_factory: pytest.TempPathFactory, request: pytest.FixtureRequest) -> Path:
    """Share the run's build and installation directories across local xdist workers."""
    base = tmp_path_factory.getbasetemp()
    return base.parent if hasattr(request.config, 'workerinput') else base


def _prepare_once(folder: Path, prepare: Callable[[], object]) -> None:
    with folder.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ready = folder / '.ready'
        if ready.exists():
            return
        if folder.exists():
            pytest.fail(f'Wheel setup did not complete in {folder.name}')
        folder.mkdir()
        prepare()
        ready.touch()


@pytest.fixture(scope='session')
def artifacts(wheel_workspace: Path) -> Artifacts:
    """Build the author wheel from the pinned build dependencies."""
    folder = wheel_workspace / 'author-artifacts'
    _prepare_once(
        folder, lambda: subprocess.run([str(_ROOT / 'build_verified.sh'), str(folder)], check=True, capture_output=True)
    )
    hashes = {
        name: digest for digest, name in (line.split() for line in (folder / 'SHA256SUMS').read_text().splitlines())
    }
    (wheel,) = folder.glob('qarness_author_mcp-*-py3-none-any.whl')
    return Artifacts(wheel, folder / 'requirements.lock', hashes[wheel.name], hashes['requirements.lock'])


def _install_wheel(root: Path, artifacts: Artifacts) -> None:
    env = root / 'venv'
    python = env / 'bin/python'
    python_source = os.environ.get('QARNESS_WHEEL_PYTHON', sys.executable)
    subprocess.run(['uv', 'venv', '--python', python_source, str(env)], check=True, capture_output=True)
    subprocess.run(artifacts.command(python), cwd=root, check=True, capture_output=True)
    subprocess.run(['uv', 'pip', 'check', '--python', str(python)], check=True, capture_output=True)
    subprocess.run(
        [
            str(python),
            '-I',
            '-c',
            'import importlib.util, shutil, sysconfig; '
            'from pathlib import Path; '
            "assert importlib.util.find_spec('backend') is None; "
            "assert shutil.which('docker') is None; "
            'import qarness_author_mcp; '
            'assert Path(qarness_author_mcp.__file__).resolve().is_relative_to('
            "Path(sysconfig.get_path('purelib')).resolve())",
        ],
        cwd=root,
        env={'PATH': str(env / 'bin')},
        check=True,
        capture_output=True,
    )
    support = root / 'test_support'
    support.mkdir()
    shutil.copyfile(Path(__file__).with_name('vault_sitecustomize.py'), support / 'sitecustomize.py')


@pytest.fixture(scope='session')
def installed_wheel(artifacts: Artifacts, wheel_workspace: Path) -> tuple[Path, Path]:
    """Install from verified artifacts with no controller source in the environment."""
    root = wheel_workspace / 'author-install'
    _prepare_once(root, lambda: _install_wheel(root, artifacts))
    return root / 'venv/bin/qarness-author-mcp', root / 'test_support'


@pytest.fixture
def installation(installed_wheel: tuple[Path, Path], tmp_path: Path) -> tuple[Path, Path, Path]:
    """Give each client subprocess its own working directory and config path."""
    return tmp_path, *installed_wheel


def test_wheel_harness_detects_key_passed_to_subprocess(installation: tuple[Path, Path, Path]) -> None:
    """Observe explicit child environments even when the parent never exports the key."""
    root, executable, support = installation
    result = subprocess.run(
        [
            str(executable.with_name('python')),
            '-c',
            "import subprocess, sys; subprocess.run([sys.executable, '-c', 'pass'], "
            "env={'FIXTURE_AUTHOR_KEY': 'qwa_' + 'A' * 44}, check=True)",
        ],
        cwd=root,
        env={'PYTHONPATH': str(support)},
        check=True,
        capture_output=True,
    )
    assert result.stderr == _ENV_LEAK + b'\n'


@pytest.mark.parametrize('artifact', ['wheel', 'lock'])
@pytest.mark.parametrize('damage', ['tampered', 'missing'])
def test_install_refuses_unverified_artifacts(artifacts: Artifacts, tmp_path: Path, artifact: str, damage: str) -> None:
    """Reject bad or missing files before invoking any dependency installer."""
    copies = Artifacts(
        tmp_path / artifacts.wheel.name, tmp_path / artifacts.lock.name, artifacts.wheel_hash, artifacts.lock_hash
    )
    for name in ('wheel', 'lock'):
        if name == artifact and damage == 'missing':
            continue
        data = getattr(artifacts, name).read_bytes()
        getattr(copies, name).write_bytes(data + b'corruption' if name == artifact else data)
    result = subprocess.run(copies.command(Path('/missing/python')), cwd=tmp_path, capture_output=True, check=False)
    assert result.returncode == 2
    expected = b'SHA-256 mismatch' if damage == 'tampered' else b'required artifact'
    assert expected in result.stderr


@pytest.fixture
async def vault() -> AsyncIterator[tuple[int, dict[str, str]]]:
    """Expose a test-only in-memory substitute for the OS keyring."""
    secrets: dict[str, str] = {}

    async def exchange(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request = json.loads(await reader.readline())
        account = request['account']
        if request['service'] != 'qarness-author-mcp':
            writer.close()
            return
        if 'password' in request:
            secrets[account] = request['password']
        writer.write(json.dumps(secrets.get(account)).encode() + b'\n')
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(exchange, '127.0.0.1', 0) as listener:
        yield listener.sockets[0].getsockname()[1], secrets


@dataclass
class Controller:
    origin: str
    ca: Path
    project: UUID
    outside: UUID
    tool: UUID
    case: UUID
    blank_tool: UUID
    categories: tuple[UUID, UUID]
    writer_headers: dict[str, str]
    request_targets: list[tuple[str, bytes]]
    redirect: bool = False
    echo: str | None = None
    submissions: list[tuple[str, dict]] | None = None
    transform: Callable[[dict], dict] | None = None
    fault: str | tuple[int, dict] | None = None


@pytest.fixture
async def controller(
    administrator: UUID, isolated_db: async_sessionmaker[AsyncSession], tmp_path: Path
) -> AsyncIterator[Controller]:
    """Run the real author router over HTTPS with a normal and a hidden project."""
    async with isolated_db.begin() as db:
        writer = await add_human(db, email='wheel-writer@example.org', hashed_password='fixture', role='user')
        project = await projects.create_project(db, key='QA', name='Visible')
        outside = await projects.create_project(db, key='HIDDEN', name='Hidden')
        db.add(AccountProject(account_id=writer, project_id=project.id))
        tool = await tools.create_tool(
            db, project.id, tools.ToolContent('Inspect', 'Inspect layout', False, 'Guide'), actor_id=administrator
        )
        blank_tool = await tools.create_tool(
            db, project.id, tools.ToolContent('Blank', 'Blank usage', False, ''), actor_id=administrator
        )
        selected = await categories.create_category(db, project.id, '주문')
        unused = await categories.create_category(db, project.id, '결제')
        steps = (test_cases.Step('Step', 'Inspect'),)
        case = await test_cases.create_case(
            db,
            project.id,
            test_cases.CaseContent('Inspect', 'Outline', False, steps, (tool.id,), (selected.id,)),
            actor_id=administrator,
        )
    cert = tmp_path / 'localhost.pem'
    tls_key = tmp_path / 'localhost-key.pem'
    subprocess.run(
        [
            'openssl',
            'req',
            '-x509',
            '-newkey',
            'rsa:2048',
            '-nodes',
            '-days',
            '1',
            '-subj',
            '/CN=localhost',
            '-addext',
            'subjectAltName=DNS:localhost,IP:127.0.0.1',
            '-keyout',
            str(tls_key),
            '-out',
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    app = registrar.register_app()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        port = sock.getsockname()[1]
        state = Controller(
            origin=f'https://127.0.0.1:{port}',
            ca=cert,
            project=project.id,
            outside=outside.id,
            tool=tool.id,
            case=case.id,
            blank_tool=blank_tool.id,
            categories=(selected.id, unused.id),
            writer_headers=await issue_session_headers(isolated_db, writer),
            request_targets=[],
        )

        released = asyncio.Event()

        async def observed(scope: Scope, receive: Receive, send: Send) -> None:
            path = scope.get('path')
            if path is not None:
                state.request_targets.append((path, scope.get('query_string', b'')))
            if path == _API + 'guide_get':
                if state.redirect:
                    location = f'https://localhost:{port}/unexpected'.encode()
                    await send({'type': 'http.response.start', 'status': 307, 'headers': [(b'location', location)]})
                    await send({'type': 'http.response.body', 'body': b''})
                    return
                if state.echo:
                    await send({
                        'type': 'http.response.start',
                        'status': 200,
                        'headers': [(b'content-type', b'application/json')],
                    })
                    await send({
                        'type': 'http.response.body',
                        'body': json.dumps({'revision': 1, 'role': 'author', 'body': state.echo}).encode(),
                    })
                    return
            await _observe_upstream(app, state, released, scope, receive, send)

        ready = asyncio.Event()

        class TestServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets)
                ready.set()

        server = TestServer(
            uvicorn.Config(
                observed,
                lifespan='off',
                log_config=None,
                access_log=False,
                ssl_certfile=str(cert),
                ssl_keyfile=str(tls_key),
            )
        )
        async with asyncio.TaskGroup() as group:
            group.create_task(server.serve(sockets=[sock]))
            try:
                await asyncio.wait_for(ready.wait(), timeout=5)
                yield state
            finally:
                released.set()
                server.should_exit = True


async def _observe_upstream(
    app: ASGIApp, state: Controller, released: asyncio.Event, scope: Scope, receive: Receive, send: Send
) -> None:
    body = bytearray()
    proposal = scope.get('path') == _API + 'proposal_submit'

    async def record_request() -> Message:
        message = await receive()
        if state.submissions is not None and proposal and message['type'] == 'http.request':
            body.extend(message.get('body', b''))
            if not message.get('more_body'):
                header = dict(scope.get('headers', ())).get(b'idempotency-key', b'').decode('ascii')
                state.submissions.append((header, json.loads(body)))
        return message

    transform, state.transform = state.transform, None
    fault, state.fault = state.fault, None
    if transform is None and fault is None:
        await app(scope, record_request, send)
        return

    messages: list[Message] = []

    async def capture(message: Message) -> None:  # ruff:ignore[unused-async]
        messages.append(message)

    # The real controller must commit before the test changes or drops its response.
    await app(scope, record_request, capture)
    await _send_upstream_response(messages, send, released, fault=fault, transform=transform)


async def _send_upstream_response(
    messages: list[Message],
    send: Send,
    released: asyncio.Event,
    *,
    fault: str | tuple[int, dict] | None,
    transform: Callable[[dict], dict] | None,
) -> None:
    status = messages[0]['status']
    assert status == 200
    if fault == 'timeout':
        await released.wait()
        return
    if fault == 'response_lost':
        await send(messages[0])
        return
    data = json.loads(b''.join(message.get('body', b'') for message in messages[1:]))
    if isinstance(fault, tuple):
        status, data = fault
    elif fault == 'unavailable':
        status, data = 503, {'code': 'UNAVAILABLE', 'retryable': True}
    elif fault == 'internal_after_fix':
        status, data = 500, {'code': 'INTERNAL', 'retryable': False}
    elif fault == 'invalid_response':
        data = {'state': 'pending'}
    elif transform is not None:
        data = transform(data)
    await send({'type': 'http.response.start', 'status': status, 'headers': [(b'content-type', b'application/json')]})
    await send({'type': 'http.response.body', 'body': json.dumps(data).encode()})


def _child_env(executable: Path, support: Path, controller: Controller, port: int, root: Path) -> dict[str, str]:
    return {
        'PATH': str(executable.parent),
        'PYTHONPATH': str(support),
        'SSL_CERT_FILE': str(controller.ca),
        'QARNESS_TEST_VAULT_PORT': str(port),
        'XDG_CONFIG_HOME': str(root / 'config'),
    }


class Stdio:
    """Exchange typed JSON-RPC messages with the installed executable."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self.number = 0
        self.received: list[bytes] = []

    async def _write(self, message: dict) -> None:
        assert self.process.stdin
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0'} | message).encode() + b'\n')
        await self.process.stdin.drain()

    async def request(self, method: str, params: dict) -> dict:
        self.number += 1
        await self._write({'id': self.number, 'method': method, 'params': params})
        assert self.process.stdout
        line = await asyncio.wait_for(self.process.stdout.readline(), timeout=20)
        self.received.append(line)
        response = json.loads(line)
        assert response['id'] == self.number
        return response['result']

    async def initialize(self) -> None:
        await self.request(
            'initialize',
            {
                'protocolVersion': '2025-06-18',
                'capabilities': {},
                'clientInfo': {'name': 'wheel-test', 'version': '1'},
            },
        )
        await self._write({'method': 'notifications/initialized'})

    async def call(self, name: str, arguments: dict) -> dict:
        return await self.request('tools/call', {'name': name, 'arguments': arguments})


@contextlib.asynccontextmanager
async def _stdio(
    installation: tuple[Path, Path, Path],
    controller: Controller,
    port: int,
    token: str,
    *,
    trust_controller: bool = True,
    read_timeout: float | None = None,
) -> AsyncIterator[Stdio]:
    root, executable, support = installation
    env = _child_env(executable, support, controller, port, root)
    if not trust_controller:
        env.pop('SSL_CERT_FILE')
    if read_timeout is not None:
        env['QARNESS_TEST_HTTP_READ_TIMEOUT'] = str(read_timeout)
    process = await asyncio.create_subprocess_exec(
        executable,
        'serve',
        '--origin',
        controller.origin,
        cwd=root,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdio = Stdio(process)
    try:
        await stdio.initialize()
        yield stdio
    finally:
        try:
            assert process.stdin
            process.stdin.close()
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise
        if _ENV_LEAK in stderr:
            pytest.fail('The author client put its key in the environment.', pytrace=False)
        if any(
            token.encode() in unquote_to_bytes(query) or token in path for path, query in controller.request_targets
        ):
            pytest.fail('Author key appeared in a request URL.', pytrace=False)
        if any(token.encode() in entry for entry in [stdout, stderr, *stdio.received]):
            pytest.fail('Author key appeared in stdio or logging output.', pytrace=False)
        assert process.returncode == 0
        config = root / 'config'
        assert not config.exists() or not any(path.is_file() for path in config.rglob('*'))


def _arguments(controller: Controller) -> dict[str, Any]:
    project = {'project_id': str(controller.project)}
    return {
        'guide_get': {},
        'project_list': {},
        'project_get': project,
        'tool_list': project,
        'tool_get': project | {'id': str(controller.tool)},
        'tc_list': project,
        'tc_get': project | {'id': str(controller.case)},
        'tc_category_list': project,
        'proposal_submit': project
        | {
            'entity': 'tool',
            'idempotency_key': str(uuid.uuid4()),
            'operation': 'create',
            'reason': 'Improve coverage',
            'replacement': {
                'name': 'New tool',
                'purpose': 'Inspect',
                'bodyMarkdown': 'Open it.',
                'requiresBrowserSession': False,
            },
        },
    }


async def _issue(controller: Controller) -> tuple[str, str]:
    async with client_for_console() as client:
        response = await client.post(f'{API}/me/author-key', headers=controller.writer_headers)
    assert response.status_code == 201
    issued = response.json()
    return issued['keyId'], issued['secret']


async def _refuses_recased_ids(server: Stdio, controller: Controller, request: dict) -> None:
    """One ID written in two cases is refused before any request leaves the client."""
    before = list(controller.request_targets)
    body = request['replacement']
    for field, repeated in (('categoryIds', controller.categories[0]), ('toolIds', controller.tool)):
        body[field] = [str(repeated), str(repeated).upper()]
        _is_error(await server.call('proposal_submit', request), 422, 'INVALID_PAYLOAD')
        assert controller.request_targets == before
        body[field] = []


def _is_error(result: dict, status: int, code: str) -> None:
    assert result['isError'] and result['structuredContent'] == {
        'status': status,
        'code': code,
        'retryable': status == 503,
    }


async def test_installed_stdio_tools_and_controller_boundaries(
    installation: tuple[Path, Path, Path], controller: Controller, vault: tuple[int, dict[str, str]]
) -> None:
    """Call every tool from the wheel and reject scope, size, credential and tool violations."""
    key_id, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    async with _stdio(installation, controller, port, token) as server:
        listed = await server.request('tools/list', {})
        payloads = _arguments(controller)
        assert {tool['name'] for tool in listed['tools']} == set(payloads)
        for name, arguments in payloads.items():
            result = await server.call(name, arguments)
            assert not result['isError']
            content = result['structuredContent']
            if name == 'proposal_submit':
                assert content['state'] == 'pending' and content['proposal_id']
            if name in ('tc_list', 'tc_get'):
                case = content['items'][0] if name == 'tc_list' else content
                selected = str(controller.categories[0])
                assert case['body']['categoryIds'] == [selected]
                assert case['body']['categories'] == [{'id': selected, 'name': '주문'}]
            if name == 'tc_category_list':
                assert {item['name'] for item in content['items']} == {'주문', '결제'}
            if name == 'project_get':
                assert set(content) == {'id', 'name', 'project_key'}
        controller.submissions = submissions = []
        for operation in ('create', 'update'):
            request = _arguments(controller)['proposal_submit'] | {'entity': 'tc', 'operation': operation}
            body = _case_input()
            body['toolIds'] = []
            if operation == 'update':
                request.update(target_id=str(controller.case), base_revision=1)
            else:
                for step in body['steps']:
                    step.pop('stepNo', None)
            request['replacement'] = body
            ordered = sorted(str(item) for item in controller.categories)
            await _refuses_recased_ids(server, controller, request)
            body['categoryIds'] = ordered[::-1]
            assert not (await server.call('proposal_submit', request))['isError']
            assert submissions[-1][1]['replacement']['categoryIds'] == ordered
            if operation == 'update':
                # An omitted selection keeps the categories of the base revision.
                del body['categoryIds']
                request['idempotency_key'] = str(uuid.uuid4())
                assert not (await server.call('proposal_submit', request))['isError']
                assert 'categoryIds' not in submissions[-1][1]['replacement']
        _is_error(await server.call('proposal_approve', {}), 403, 'FORBIDDEN')
        _is_error(await server.call('project_get', {'project_id': str(controller.outside)}), 404, 'NOT_FOUND')
        _is_error(await server.call('project_list', {'size': 51}), 422, 'INVALID_PAYLOAD')
        oversized = deepcopy(payloads['proposal_submit'])
        oversized['reason'] = 'x' * _MAX_BODY
        _is_error(await server.call('proposal_submit', oversized), 413, 'PAYLOAD_TOO_LARGE')
        injected = deepcopy(payloads['proposal_submit'])
        injected['reason'] = token
        _is_error(await server.call('proposal_submit', injected), 422, 'INVALID_PAYLOAD')
        async with httpx.AsyncClient(
            verify=ssl.create_default_context(cafile=str(controller.ca)), trust_env=False
        ) as direct:
            headers = {'Authorization': f'Bearer {token}'}
            refused = await direct.post(controller.origin + _API + 'proposal_approve', headers=headers, json={})
            assert refused.status_code == 403 and refused.json()['code'] == 'FORBIDDEN'
            limited = await direct.post(controller.origin + _API + 'proposal_submit', headers=headers, json=oversized)
            assert limited.status_code == 413 and limited.json()['code'] == 'PAYLOAD_TOO_LARGE'
        async with client_for_console() as client:
            revoked = await client.request(
                'DELETE', f'{API}/me/author-key', headers=controller.writer_headers, json={'keyId': key_id}
            )
        assert revoked.status_code == 204
        _is_error(await server.call('guide_get', {}), 401, 'INVALID_CREDENTIALS')


async def test_installed_client_blocks_redirects_and_key_echoes(
    installation: tuple[Path, Path, Path], controller: Controller, vault: tuple[int, dict[str, str]]
) -> None:
    """Keep Bearer credentials away from redirect targets and suppress echoed keys."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    async with _stdio(installation, controller, port, token) as server:
        controller.redirect = True
        _is_error(await server.call('guide_get', {}), 307, 'REDIRECT_REFUSED')
        assert all(path != '/unexpected' for path, _ in controller.request_targets)
        controller.redirect = False
        controller.echo = token
        _is_error(await server.call('guide_get', {}), 502, 'INVALID_RESPONSE')


async def test_installed_blank_usage_rejected_before_http_and_readable(
    installation: tuple[Path, Path, Path],
    controller: Controller,
    vault: tuple[int, dict[str, str]],
    isolated_db: async_sessionmaker[AsyncSession],
) -> None:
    """Reject blank Tool usage before HTTP and read stored blank usage through the wheel."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    request = _arguments(controller)['proposal_submit']
    async with _stdio(installation, controller, port, token) as server:
        before = list(controller.request_targets)
        for usage in ('', ' \t\n\u3000'):
            request['replacement'] = request['replacement'] | {'bodyMarkdown': usage}
            _is_error(await server.call('proposal_submit', request), 422, 'INVALID_PAYLOAD')
            assert controller.request_targets == before
        detail = await server.call('tool_get', _arguments(controller)['tool_get'] | {'id': str(controller.blank_tool)})
        assert not detail['isError']
        assert not detail['structuredContent']['body']['bodyMarkdown']
        listing = await server.call('tool_list', _arguments(controller)['tool_list'])
        assert not listing['isError']
        entry = next(item for item in listing['structuredContent']['items'] if item['id'] == str(controller.blank_tool))
        assert not entry['body']['bodyMarkdown']
    async with isolated_db() as db:
        assert await db.scalar(select(func.count(Proposal.id))) == 0


_VECTORS = yaml.safe_load(
    (_ROOT.parents[1] / 'tests' / 'fixtures' / 'contracts' / 'author_mcp.yaml').read_text(encoding='utf-8')
)


@pytest.mark.parametrize(
    ('key', 'body', 'outcome', 'added'), [row[1:] for row in _VECTORS['mcp_submit'] if row[0] == 'initial']
)
async def test_installed_proposal_rejects_invalid_input_before_http(
    installation: tuple[Path, Path, Path],
    controller: Controller,
    vault: tuple[int, dict[str, str]],
    isolated_db: async_sessionmaker[AsyncSession],
    key: str,
    body: str,
    outcome: str,
    added: int,
) -> None:
    """Reject invalid UUIDv4 keys and unknown proposal fields without an HTTP request."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    controller.submissions = submissions = []
    request = _arguments(controller)['proposal_submit']
    if key == 'omitted':
        del request['idempotency_key']
    elif key != 'same':
        request['idempotency_key'] = {
            'blank': '  ',
            'malformed': 'invalid',
            'wrong_version': 'ba3d1685-ca69-1acc-9e47-14d0aeeffda1',
        }[key]
    if body == 'unknown_field':
        request['unrecognized'] = True
    elif body == 'unknown_step_field':
        case = _case_input()
        case['steps'][0]['unrecognized'] = True
        request |= {'entity': 'tc', 'replacement': case}
    async with _stdio(installation, controller, port, token) as server:
        _is_error(await server.call('proposal_submit', request), 422, outcome)
    assert submissions == []
    async with isolated_db() as db:
        assert await db.scalar(select(func.count(Proposal.id))) == added


def _case_input() -> dict[str, Any]:
    """Drop the read-only category names from the vector's TC body."""
    body = deepcopy(_VECTORS['mcp_bodies']['tc'])
    del body['categories']
    return body


def _wire_submission(request: dict) -> tuple[str, dict]:
    return request['idempotency_key'], {name: value for name, value in request.items() if name != 'idempotency_key'}


@pytest.mark.parametrize(
    ('scenario', 'key', 'body', 'outcome', 'added'), [row for row in _VECTORS['mcp_submit'] if row[0] != 'initial']
)
async def test_installed_proposal_replay_contract(
    installation: tuple[Path, Path, Path],
    controller: Controller,
    vault: tuple[int, dict[str, str]],
    isolated_db: async_sessionmaker[AsyncSession],
    scenario: str,
    key: str,
    body: str,
    outcome: str,
    added: int,
) -> None:
    """Send the caller's key as a header and verify retries against a real committed proposal."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    controller.submissions = submissions = []
    request = _arguments(controller)['proposal_submit'] | {'replacement': _VECTORS['mcp_bodies']['tool']}
    retry = request.copy()
    if key == 'new':
        retry['idempotency_key'] = str(uuid.uuid4())
    if body == 'changed':
        retry['reason'] = 'Changed reason'
    faults = {
        'timeout': (503, 'UNAVAILABLE'),
        'response_lost': (503, 'UNAVAILABLE'),
        'unavailable': (503, 'UNAVAILABLE'),
        'invalid_response': (502, 'INVALID_RESPONSE'),
        'internal_after_fix': (500, 'INTERNAL'),
    }
    if scenario in faults:
        controller.fault = scenario
    read_timeout = 2.0 if scenario == 'timeout' else None
    async with _stdio(installation, controller, port, token, read_timeout=read_timeout) as server:
        first = await server.call('proposal_submit', request)
        if scenario in faults:
            _is_error(first, *faults[scenario])
        else:
            assert not first['isError']
        assert submissions == [_wire_submission(request)]
        async with isolated_db() as db:
            original = (await db.scalars(select(Proposal.id))).one()
        if scenario != 'stdio_restart':
            again = await server.call('proposal_submit', retry)
    if scenario == 'stdio_restart':
        async with _stdio(installation, controller, port, token) as restarted:
            await restarted.request('tools/list', {})
            again = await restarted.call('proposal_submit', retry)

    assert submissions[-1] == _wire_submission(retry)
    assert len(submissions) == 2
    if outcome == 'REQUEST_CHANGED':
        _is_error(again, 409, outcome)
    else:
        assert not again['isError']
        receipt = again['structuredContent']
        assert receipt['state'] == 'pending'
        assert (UUID(receipt['proposal_id']) == original) == (outcome == 'original_receipt')
    async with isolated_db() as db:
        assert await db.scalar(select(func.count(Proposal.id))) == 1 + added


_REMOVE = object()
_OUTPUT_CHANGES = {
    'extra_root': (('unknown',), {'text': 'unrecognized'}),
    'extra_item': (('unknown',), ['unrecognized']),
    'extra_body': (('body', 'unknown'), 'unrecognized'),
    'extra_step': (('body', 'steps', 0, 'unknown'), 'unrecognized'),
    'missing_category': (('body', 'categoryIds'), _REMOVE),
    'long_category': (('body', 'categories', 0, 'name'), '가' * 51),
    'nul_category': (('body', 'categories', 0, 'name'), 'QA\x00'),
    'bad_category': (('body', 'categoryIds'), ['QA']),
    'mismatched_refs': (('body', 'categoryIds'), []),
    'same_id_two_names': (('body', 'categories'), None),
    'missing_ref_name': (('name',), _REMOVE),
    'missing_name': (('body', 'name'), _REMOVE),
    'bad_step': (('body', 'steps', 0, 'stepNo'), '1'),
    'float_revision': (('revision',), 1.0),
    'bad_boolean': (('body', 'requiresBrowserSession'), 'false'),
    'missing_body': (('body',), _REMOVE),
    'bad_cursor': (('next_cursor',), 'invalid'),
    'bad_state': (('state',), 'approved'),
    'reflected_key_in_extra': (('body', 'unknown'), None),
}


def _change_output(data: dict, variation: str, token: str) -> dict:
    path, value = _OUTPUT_CHANGES[variation]
    node = data if path[0] == 'next_cursor' else data.get('items', [data])[0]
    for segment in path[:-1]:
        node = node[segment]
    if value is _REMOVE:
        del node[path[-1]]
        return data
    if variation == 'reflected_key_in_extra':
        value = [{'nested': token}]
    elif variation == 'same_id_two_names':
        (named,) = node[path[-1]]
        value = [named, named | {'name': '다른 이름'}]
    node[path[-1]] = value
    return data


@pytest.mark.parametrize(('tool', 'variation', 'outcome'), _VECTORS['mcp_output'])
async def test_installed_output_projection_contract(
    installation: tuple[Path, Path, Path],
    controller: Controller,
    vault: tuple[int, dict[str, str]],
    tool: str,
    variation: str,
    outcome: str,
) -> None:
    """Apply the same schema projection to MCP text and structured results."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    request = _arguments(controller)[tool]
    async with _stdio(installation, controller, port, token) as server:
        expected = await server.call(tool, request)
        assert not expected['isError']
        controller.transform = lambda data: _change_output(data, variation, token)
        result = await server.call(tool, request)
        if outcome == 'projected':
            assert not result['isError']
            assert result['structuredContent'] == expected['structuredContent']
        else:
            _is_error(result, 502, outcome)
        (text,) = result['content']
        assert json.loads(text['text']) == result['structuredContent']


@pytest.mark.parametrize(
    ('stage', 'matches', 'status', 'code', 'retryable'),
    yaml.safe_load(
        (_ROOT.parents[1] / 'tests' / 'fixtures' / 'contracts' / 'author_tools.yaml').read_text(encoding='utf-8')
    )['author_server_errors'],
)
async def test_installed_server_error_contract(
    installation: tuple[Path, Path, Path],
    controller: Controller,
    vault: tuple[int, dict[str, str]],
    stage: str,
    *,
    matches: bool,
    status: int,
    code: str,
    retryable: bool,
) -> None:
    """Preserve the server's supported error triples and reject inconsistent wire values."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    controller.fault = status, {'code': code, 'retryable': retryable, 'reason': 'Upstream detail'}
    async with _stdio(installation, controller, port, token) as server:
        result = await server.call('guide_get', {})
    if matches or (stage == 'response_model' and (status, code, retryable) == (503, 'UNAVAILABLE', True)):
        # The client sees the wire values and cannot infer the server's failing stage.
        _is_error(result, status, code)
    else:
        _is_error(result, 502, 'INVALID_RESPONSE')


def _read_terminal(master: int) -> bytes:
    if not select_terminal([master], [], [], 5)[0]:
        pytest.fail('Expected the CLI to use the terminal.', pytrace=False)
    return os.read(master, 4096)


async def test_installed_registration_turns_off_terminal_echo(
    installation: tuple[Path, Path, Path], controller: Controller, vault: tuple[int, dict[str, str]]
) -> None:
    """Register into the OS-store substitute using a hidden terminal prompt."""
    _, token = await _issue(controller)
    root, executable, support = installation
    port, secrets = vault
    master, slave = pty.openpty()
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            'configure',
            '--origin',
            controller.origin,
            cwd=root,
            env=_child_env(executable, support, controller, port, root),
            stdin=slave,
            stdout=asyncio.subprocess.PIPE,
            stderr=slave,
            start_new_session=True,
        )
        try:
            prompt = await asyncio.to_thread(_read_terminal, master)
            assert b'Author key:' in prompt
            assert not termios.tcgetattr(master)[3] & termios.ECHO
            os.write(master, token.encode() + b'\n')
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=5)
            terminal = await asyncio.to_thread(_read_terminal, master)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    finally:
        os.close(master)
        os.close(slave)
    if any(token.encode() in data for data in (prompt, stdout, terminal)):
        pytest.fail('The registration key was echoed.', pytrace=False)
    if _ENV_LEAK in terminal:
        pytest.fail('The configure command put its key in the environment.', pytrace=False)
    assert process.returncode == 0
    assert b'Author key saved.' in terminal
    if secrets.get(controller.origin) != token:
        pytest.fail('The credential store did not receive the author key.', pytrace=False)


async def test_installed_key_is_scoped_to_exact_https_origin(
    installation: tuple[Path, Path, Path], controller: Controller, vault: tuple[int, dict[str, str]]
) -> None:
    """Use separate keyring entries for distinct origins, even if both name the same TLS listener."""
    _, token = await _issue(controller)
    port, secrets = vault
    secrets[controller.origin] = token
    other = replace(controller, origin=controller.origin.replace('127.0.0.1', 'localhost'))
    async with _stdio(installation, other, port, token) as server:
        _is_error(await server.call('guide_get', {}), 401, 'KEY_NOT_CONFIGURED')
    assert controller.request_targets == []


async def test_installed_client_requires_https_and_trusted_certificates(
    installation: tuple[Path, Path, Path], controller: Controller, vault: tuple[int, dict[str, str]]
) -> None:
    """Reject an insecure origin and never send the key through a failed TLS handshake."""
    root, executable, support = installation
    port, secrets = vault
    _, token = await _issue(controller)
    secrets[controller.origin] = token
    invalid = await asyncio.create_subprocess_exec(
        executable,
        'serve',
        '--origin',
        controller.origin.replace('https:', 'http:'),
        cwd=root,
        env=_child_env(executable, support, controller, port, root),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(invalid.communicate(), timeout=5)
    assert invalid.returncode == 2 and not stdout and b'Enter an HTTPS origin' in stderr
    async with _stdio(installation, controller, port, token, trust_controller=False) as server:
        _is_error(await server.call('guide_get', {}), 503, 'UNAVAILABLE')
    assert controller.request_targets == []
