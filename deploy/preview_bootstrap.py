"""Initialize the preview through its image and verify the HTTPS console."""

import json
import re
import tomllib

from contextlib import contextmanager, suppress
from http.client import HTTPException
from http.cookiejar import CookieJar
from pathlib import Path
from ssl import SSLCertVerificationError, create_default_context
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import IO, TYPE_CHECKING
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from backend.app.user.service.bootstrap import normalize_human_email, validate_human_password
from deploy.preview_target import CONFIG_FILE, PreviewError, command

if TYPE_CHECKING:
    from collections.abc import Generator
    from http.client import HTTPMessage, HTTPResponse
    from ssl import SSLContext

DATA_FILE = 'deploy/preview-data.json'
API = '/api/v1/console'
STARTUP_SECONDS = 90
TRANSIENT_STATUSES = {408, 502, 503, 504}

# Only the in-container Python process sees the secrets. In particular, changing
# sys.argv does not change the process arguments exposed by Docker or the host.
ADMIN_SCRIPT = """
import io
import json
import os
import sys

environment, email, password = json.load(sys.stdin)
os.environ.update(environment)
sys.argv = ['qarness', 'users', 'create', '--role', 'admin', f'--email={email}']
sys.stdin = io.TextIOWrapper(io.BytesIO(password.encode()))
from backend.cli.users import main

raise SystemExit(main())
"""

SERVER_SCRIPT = """
import json
import os
import sys
from pathlib import Path
from threading import Thread

environment, certificate, key = json.loads(sys.stdin.buffer.readline())
os.environ.update(environment)
os.umask(0o077)
Path('/tmp/preview.pem').write_text(certificate)
Path('/tmp/preview.key').write_text(key)
import uvicorn

def exit_on_disconnect():
    sys.stdin.buffer.read()
    os._exit(0)

Thread(target=exit_on_disconnect, daemon=True).start()
uvicorn.run('backend.main:app', host='0.0.0.0', port=8000, access_log=False,
            ssl_certfile='/tmp/preview.pem', ssl_keyfile='/tmp/preview.key')
"""


def validate_admin(email: str, password: str) -> str:
    try:
        normalized = normalize_human_email(email)
    except ValueError:
        raise PreviewError('admin_input: invalid_email') from None
    try:
        validate_human_password(password)
        # The first-admin CLI reads a single line from stdin.
        if '\n' in password:
            raise ValueError
    except ValueError:
        raise PreviewError('admin_input: invalid_password') from None
    return normalized


def app_environment(tree: Path) -> dict[str, str]:
    return tomllib.loads((tree / CONFIG_FILE).read_text())['env'] | {
        'LOG_FILE_ENABLE': 'false',
    }


def check_local_docker(tree: Path) -> str:
    try:
        endpoint = command(
            'docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}', cwd=tree, timeout=5
        )
        host = endpoint.decode().strip()
        if not host.startswith('unix://'):
            raise PreviewError('local_image: local_docker_required')
        command('docker', 'info', '--format', '{{.ServerVersion}}', cwd=tree, timeout=5)
    except OSError, RuntimeError, TimeoutExpired:
        raise PreviewError('local_image: docker_unavailable') from None
    return host


@contextmanager
def pull_image(tree: Path, fly: str, image: str, environment: dict[str, str], *, host: str) -> Generator[None]:
    try:
        command('docker', 'image', 'inspect', image, cwd=tree, timeout=5)
    except RuntimeError:
        missing = True
    else:
        missing = False
    remove_image = False
    try:
        with TemporaryDirectory(prefix='qarness-docker-') as directory:
            env = environment | {'DOCKER_CONFIG': directory, 'DOCKER_HOST': host}
            command(fly, 'auth', 'docker', cwd=tree, env=env)
            remove_image = missing
            command('docker', 'pull', '--platform', 'linux/amd64', image, cwd=tree, env=env, timeout=300)
        yield
    finally:
        if remove_image:
            with suppress(Exception):
                command('docker', 'image', 'rm', '--no-prune', image, cwd=tree, timeout=10)


class LocalImage:
    def __init__(self, tree: Path, image: str, environment: dict[str, str]) -> None:
        self.tree = tree
        self.image = image
        self.environment = environment

    @contextmanager
    def container(self, script: str, *options: str) -> Generator[str]:
        name = f'qarness-preview-{uuid4().hex}'
        try:
            command(
                'docker',
                'create',
                '-i',
                '--name',
                name,
                '--platform',
                'linux/amd64',
                '--pull',
                'never',
                '--log-driver',
                'none',
                '--tmpfs',
                '/tmp',
                *options,
                self.image,
                'python',
                '-B',
                '-c',
                script,
                cwd=self.tree,
            )
        except BaseException:
            with suppress(Exception):
                command('docker', 'rm', '-f', name, cwd=self.tree)
            raise
        try:
            yield name
        finally:
            command('docker', 'rm', '-f', name, cwd=self.tree)

    def create_admin(self, email: str, password: str) -> None:
        with self.container(ADMIN_SCRIPT) as name:
            command(
                'docker',
                'start',
                '-ai',
                name,
                cwd=self.tree,
                data=json.dumps([self.environment, email, password]).encode(),
            )

    def register_examples(self, sha: str, email: str, password: str, examples: dict) -> None:
        with self.server() as (origin, tls):
            console = Console(origin, 'examples', tls)
            console.wait_until_ready(sha)
            with console.session(email, password):
                console.register(examples)

    @contextmanager
    def server(self) -> Generator[tuple[str, SSLContext]]:
        with TemporaryDirectory(prefix='qarness-preview-tls-') as directory:
            certificate, key = self.certificate(directory)
            tls = create_default_context(cadata=certificate)
            with self.container(SERVER_SCRIPT, '--publish', '127.0.0.1::8000') as name:
                process = Popen(
                    ['docker', 'start', '-ai', name],
                    cwd=self.tree,
                    stdin=PIPE,
                    stdout=DEVNULL,
                    stderr=DEVNULL,
                )
                try:
                    origin = self.server_origin(name, process)
                    env = self.environment | {
                        'PUBLIC_ORIGIN': origin,
                        'CORS_ALLOWED_ORIGINS': json.dumps([origin]),
                    }
                    assert process.stdin is not None
                    # Keep stdin open so the server exits if the attach stream is lost.
                    process.stdin.write(json.dumps([env, certificate, key]).encode() + b'\n')
                    process.stdin.flush()
                    yield origin, tls
                finally:
                    # Close the attach client before removing the container in the enclosing context.
                    with suppress(Exception):
                        if process.stdin is not None:
                            process.stdin.close()
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=10)

    def server_origin(self, name: str, process: Popen[bytes]) -> str:
        deadline = monotonic() + 15
        while process.poll() is None and monotonic() < deadline:
            try:
                address = command('docker', 'port', name, '8000/tcp', cwd=self.tree, timeout=3).decode().strip()
            except RuntimeError:
                address = ''
            if address:
                if re.fullmatch(r'127\.0\.0\.1:[0-9]+', address):
                    return f'https://{address}'
                break
            sleep(0.1)
        raise PreviewError('examples: local_https_unavailable')

    def certificate(self, directory: str) -> tuple[str, str]:
        key = Path(directory) / 'key.pem'
        certificate = Path(directory) / 'cert.pem'
        command(
            'openssl',
            'req',
            '-x509',
            '-newkey',
            'rsa:2048',
            '-nodes',
            '-days',
            '1',
            '-subj',
            '/CN=127.0.0.1',
            '-addext',
            'subjectAltName=IP:127.0.0.1',
            '-keyout',
            str(key),
            '-out',
            str(certificate),
            cwd=self.tree,
        )
        return certificate.read_text(), key.read_text()


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> None:
        return None


class Console:
    def __init__(self, origin: str, stage: str, tls: SSLContext | None = None) -> None:
        if not origin.startswith('https://'):
            raise PreviewError(f'{stage}: https_required')
        self.origin = origin
        self.stage = stage
        self.deadline = monotonic() + STARTUP_SECONDS
        self.opener = build_opener(
            ProxyHandler({}),
            NoRedirects(),
            HTTPCookieProcessor(CookieJar()),
            HTTPSHandler(context=tls or create_default_context()),
        )
        self.headers = {'Origin': origin, 'Content-Type': 'application/json', 'Cache-Control': 'no-cache'}

    def request(
        self,
        method: str,
        path: str,
        status: int,
        reason: str,
        *,
        body: dict | None = None,
        expected: dict | None = None,
        retry: bool = False,
        key: str | None = None,
    ) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        headers = self.headers if key is None else self.headers | {'Idempotency-Key': key}
        request = Request(self.origin + path, data, headers, method=method)  # ruff:ignore[suspicious-url-open-usage]
        while True:
            failure = 'connection_failed'
            received_status = None
            try:
                timeout = max(0.1, min(5.0, self.deadline - monotonic())) if retry else 5.0
                with self.opener.open(request, timeout=timeout) as response:
                    received_status = response.status
                    failure = reason
                    payload = self.response_payload(response, status, expected or {})
                    if payload is not None:
                        return payload
                    transient = path in ('/health', '/ready')
            except HTTPError as error:
                error.close()
                received_status = error.code
                failure = reason
                if path == API + '/login' and error.code == 401:
                    failure = 'admin_credentials_rejected'
                transient = error.code in TRANSIENT_STATUSES
            except URLError as error:
                transient = not isinstance(error.reason, SSLCertVerificationError)
                if not transient:
                    failure = 'tls_verification_failed'
            except OSError, HTTPException:
                failure = 'connection_failed'
                transient = True
            except ValueError:
                failure = reason
                transient = False
            if not (retry and transient) or monotonic() >= self.deadline:
                status_suffix = f' ({received_status})' if received_status is not None else ''
                raise PreviewError(f'{self.stage}: {failure}{status_suffix}')
            sleep(min(1.0, max(0, self.deadline - monotonic())))

    @staticmethod
    def response_payload(response: HTTPResponse, status: int, expected: dict) -> dict | None:
        if response.status != status:
            return None
        payload = {} if status == 204 else json.loads(response.read(65_536))
        if isinstance(payload, dict) and all(payload.get(key) == value for key, value in expected.items()):
            return payload
        return None

    def wait_until_ready(self, sha: str) -> None:
        self.request(
            'GET',
            '/health',
            200,
            'health_mismatch',
            expected={'status': 'ok', 'buildCommit': sha},
            retry=True,
        )
        self.request('GET', '/ready', 200, 'not_ready', expected={'state': 'ready'}, retry=True)

    @contextmanager
    def session(self, email: str, password: str) -> Generator[str]:
        login = self.request(
            'POST',
            API + '/login',
            200,
            'login_failed',
            body={'email': email, 'password': password},
            retry=True,
        )
        user_id = login.get('userId')
        if not isinstance(user_id, str) or not user_id:
            raise PreviewError(f'{self.stage}: login_failed')
        self.headers['X-QA-User'] = user_id
        try:
            if login.get('mustChangePassword') is not False:
                raise PreviewError(f'{self.stage}: admin_password_change_required')
            yield user_id
        except BaseException:
            with suppress(Exception):
                self.request('DELETE', API + '/session', 204, 'logout_failed')
            raise
        else:
            self.request('DELETE', API + '/session', 204, 'logout_failed', retry=True)
        finally:
            del self.headers['X-QA-User']

    def register(self, examples: dict) -> None:
        project = self.request('POST', API + '/projects', 201, 'project_failed', body=examples['project'])
        path = f'{API}/projects/{project["id"]}'
        self.request('POST', path + '/sut-targets', 200, 'sut_failed', body=examples['sut'])
        tools = {
            key: self.request('POST', path + '/tools', 201, 'tool_failed', body=tool)['id']
            for key, tool in examples['tools'].items()
        }
        categories = {
            key: self.request('POST', path + '/tc-categories', 201, 'category_failed', body={'name': name})['id']
            for key, name in examples['categories'].items()
        }
        for case in examples['testCases']:
            body = case | {
                'toolIds': [tools[key] for key in case['toolIds']],
                'categoryIds': [categories[key] for key in case.get('categoryIds', [])],
            }
            self.request('POST', path + '/test-cases', 201, 'tc_failed', body=body, key=str(uuid4()))


def accept_public(origin: str, sha: str, email: str, password: str) -> None:
    console = Console(origin, 'public')
    console.wait_until_ready(sha)
    with console.session(email, password) as user_id:
        console.request(
            'GET',
            API + '/me',
            200,
            'admin_identity_mismatch',
            retry=True,
            expected={
                'id': user_id,
                'role': 'admin',
                'isAdmin': True,
            },
        )
