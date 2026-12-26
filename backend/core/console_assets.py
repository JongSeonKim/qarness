"""Serve Vite assets and their build-time Brotli representations."""

import errno
import re
import stat

from mimetypes import guess_file_type
from pathlib import Path
from typing import TYPE_CHECKING

from anyio import to_thread
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse
from starlette.staticfiles import NotModifiedResponse, StaticFiles

if TYPE_CHECKING:
    from os import stat_result

    from starlette.responses import Response
    from starlette.types import Message, Receive, Scope, Send

_VITE_HASHED_NAME = re.compile(r'.+-[A-Za-z0-9_-]{8}\.[^.]+')
_IMMUTABLE = 'public, max-age=31536000, immutable'


def _accepts_brotli(headers: Headers) -> bool:
    wildcard = False
    for value in headers.getlist('accept-encoding'):
        for item in value.split(','):
            coding, _, weight = item.lower().partition(';')
            coding = coding.strip()
            if coding not in ('br', '*'):
                continue
            key, _, quality = weight.strip().partition('=')
            try:
                accepted = not weight or (key.strip() == 'q' and 0 < float(quality) <= 1)
            except ValueError:
                accepted = False
            if coding == 'br':
                return accepted
            wildcard = accepted
    return wildcard


class ConsoleAssets(StaticFiles):
    """Serve immutable build assets while keeping Brotli sidecars private."""

    def _lookup_file(self, path: str) -> tuple[str, stat_result | None]:
        try:
            location, metadata = self.lookup_path(path)
            if metadata is not None and stat.S_ISREG(metadata.st_mode):
                return location, metadata
        except PermissionError as exc:
            raise HTTPException(status_code=401) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404) from exc
        except OSError as exc:
            if exc.errno != errno.ENAMETOOLONG:
                raise
        return '', None

    def _lookup_asset(self, path: str) -> tuple[str, stat_result, str, stat_result | None]:
        original, original_stat = self._lookup_file(path)
        if original_stat is None:
            raise HTTPException(status_code=404)
        if Path(path).suffix in ('.js', '.css'):
            sidecar, sidecar_stat = self._lookup_file(f'{path}.br')
            return original, original_stat, sidecar, sidecar_stat
        return original, original_stat, '', None

    async def get_response(self, path: str, scope: Scope) -> Response:
        if scope['method'] not in ('GET', 'HEAD'):
            raise HTTPException(status_code=405, headers={'Allow': 'GET, HEAD'})
        if path.endswith('.br'):
            raise HTTPException(status_code=404)

        original, original_stat, sidecar, sidecar_stat = await to_thread.run_sync(self._lookup_asset, path)
        request_headers = Headers(scope=scope)
        encoded = sidecar_stat is not None and _accepts_brotli(request_headers)
        response = _AssetResponse(
            sidecar if encoded else original,
            media_type=guess_file_type(path)[0],
            stat_result=sidecar_stat if encoded else original_stat,
        )
        if sidecar_stat is not None:
            response.headers.add_vary_header('Accept-Encoding')
        if encoded:
            response.headers['Content-Encoding'] = 'br'
            response.headers['ETag'] = f'{response.headers["etag"][:-1]}-br"'
        if _VITE_HASHED_NAME.fullmatch(Path(path).name) and not path.endswith(('.html', '.map')):
            response.headers['Cache-Control'] = _IMMUTABLE
        if self.is_not_modified(response.headers, request_headers):
            return NotModifiedResponse(response.headers)

        return response


class _AssetResponse(FileResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # A multipart envelope cannot carry the sidecar's Content-Encoding.
        encoded = 'content-encoding' in self.headers
        if scope['method'] == 'HEAD' or (encoded and ',' in Headers(scope=scope).get('range', '')):
            scope = {**scope, 'headers': [(name, value) for name, value in scope['headers'] if name != b'range']}

        async def send_with_vary(message: Message) -> None:
            # FileResponse constructs its own response for range errors.
            if message['type'] == 'http.response.start' and message['status'] in (400, 416):
                MutableHeaders(scope=message).add_vary_header('Accept-Encoding')
            await send(message)

        await super().__call__(scope, receive, send_with_vary if 'vary' in self.headers else send)
