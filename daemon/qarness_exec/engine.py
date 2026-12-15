"""Minimal Docker Engine client for the daemon's local Unix socket."""

import builtins  # ruff:ignore[typing-only-standard-library-import] -- Required by runtime type introspection.
import http.client
import json
import os
import re
import socket

from typing import cast
from urllib.parse import quote

IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
CONTAINER_ID = re.compile(r'[0-9a-f]{64}')


class EngineError(ValueError):
    def __init__(self, code: str, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def json_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise EngineError('ENGINE_RESPONSE_INVALID', 'expected a Docker response object')
    return cast('dict[str, object]', value)


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__('localhost', timeout=5)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class Engine:
    def __init__(self, docker_host: str) -> None:
        if not docker_host.startswith('unix:///'):
            raise EngineError('ENGINE_UNAVAILABLE', 'DOCKER_HOST must name an absolute Unix socket')
        self.socket_path = docker_host.removeprefix('unix://')

    @classmethod
    def from_env(cls) -> Engine:
        return cls(os.environ.get('DOCKER_HOST', 'unix:///engine/docker.sock'))

    def request(self, method: str, path: str, body: dict[str, builtins.object] | None = None) -> bytes:
        connection = _UnixConnection(self.socket_path)
        try:
            if body is None:
                connection.request(method, path)
            else:
                connection.request(method, path, json.dumps(body), {'Content-Type': 'application/json'})
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                # Engine error bodies can contain host paths or container configuration.
                raise EngineError(
                    'ENGINE_REQUEST_FAILED',
                    f'Docker {method} returned HTTP {response.status}',
                    status=response.status,
                )
            data = response.read(1_048_577)
            if len(data) > 1_048_576:
                raise EngineError('ENGINE_RESPONSE_INVALID', 'Docker response exceeded 1 MiB')
        except EngineError:
            raise
        except OSError, http.client.HTTPException, ValueError:
            raise EngineError('ENGINE_UNAVAILABLE', 'Docker Unix socket request failed') from None
        else:
            return data
        finally:
            connection.close()

    def object(
        self, method: str, path: str, body: dict[str, builtins.object] | None = None
    ) -> dict[str, builtins.object]:
        try:
            return json_object(json.loads(self.request(method, path, body)))
        except json.JSONDecodeError, UnicodeError:
            raise EngineError('ENGINE_RESPONSE_INVALID', 'Docker returned invalid JSON') from None

    def ping(self) -> None:
        if self.request('GET', '/_ping').strip() != b'OK':
            raise EngineError('ENGINE_UNAVAILABLE', 'Docker ping did not return OK')

    def inspect_container(self, container: str) -> dict[str, builtins.object]:
        return self.object('GET', f'/containers/{quote(container, safe="")}/json')

    def inspect_image(self, role: str, ref: str) -> dict[str, builtins.object]:
        try:
            return self.object('GET', f'/images/{quote(ref, safe="/")}/json')
        except EngineError as error:
            if error.status == 404:
                raise EngineError('IMAGE_REF_INVALID', f'{role} image is absent locally') from None
            raise
