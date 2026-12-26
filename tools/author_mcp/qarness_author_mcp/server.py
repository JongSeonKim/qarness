import asyncio
import json
import ssl

from importlib.metadata import version
from uuid import UUID

import httpx

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .contract import CONTRACT, INPUTS, project_output
from .settings import ConfigurationError, read_key

_MAX_BODY = 1024 * 1024
_TOOLS_PATH = '/api/v1/author/tools/'
_DESCRIPTIONS = {
    'guide_get': 'Read the author guidelines.',
    'project_list': 'List accessible projects.',
    'project_get': 'Read one accessible project.',
    'tool_list': 'List Tool definitions in a project.',
    'tool_get': 'Read a Tool definition and its current revision.',
    'tc_list': 'List test cases in a project.',
    'tc_get': 'Read a test case and its current revision.',
    'tc_category_list': 'List the TC categories of a project.',
    'proposal_submit': 'Submit a whole TC or Tool replacement. Reuse its caller-generated idempotency key for retries.',
}
_ERROR_CODES = {
    401: {'INVALID_CREDENTIALS'},
    403: {'FORBIDDEN'},
    404: {'NOT_FOUND'},
    409: {'ADMIN_REQUIRED', 'REQUEST_CHANGED', 'STALE_REVISION', 'CATEGORY_DELETED'},
    413: {'PAYLOAD_TOO_LARGE'},
    422: {'INVALID_PAYLOAD'},
    500: {'INTERNAL'},
    503: {'UNAVAILABLE'},
}


def _result(data: dict, *, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type='text', text=json.dumps(data, ensure_ascii=True))],
        structuredContent=data,
        isError=error,
    )


def _failure(status: int, code: str) -> types.CallToolResult:
    return _result({'status': status, 'code': code, 'retryable': status == 503}, error=True)


def _http_error(response: httpx.Response) -> types.CallToolResult:
    status = response.status_code
    if 300 <= status < 400:
        return _failure(status, 'REDIRECT_REFUSED')
    try:
        content = response.json()
    except ValueError:
        content = None
    code = content.get('code') if isinstance(content, dict) else None
    if status in (500, 503):
        retryable = content.get('retryable') if isinstance(content, dict) else None
        if not isinstance(code, str) or code not in _ERROR_CODES[status] or retryable is not (status == 503):
            return _failure(502, 'INVALID_RESPONSE')
        return _result({'status': status, 'code': code, 'retryable': retryable}, error=True)
    if not isinstance(code, str) or code not in _ERROR_CODES.get(status, ()):
        code = 'UNEXPECTED_RESPONSE'
    return _failure(status, code)


def _repeats_an_id(body: dict) -> bool:
    """JSON Schema compares IDs as text, so one ID written in two cases passes ``uniqueItems``."""
    replacement = body['replacement']
    return any(
        len({UUID(item) for item in replacement.get(key, ())}) != len(replacement.get(key, ()))
        for key in ('categoryIds', 'toolIds')
    )


def _sort_category_ids(body: dict) -> dict:
    # An omitted selection inherits the base categories. Sending an empty list would clear them.
    replacement = body['replacement']
    if body['entity'] != 'tc' or 'categoryIds' not in replacement:
        return body
    return body | {'replacement': replacement | {'categoryIds': sorted(replacement['categoryIds'], key=str.lower)}}


def _encode(body: dict) -> bytes:
    return json.dumps(body, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


async def _invoke(client: httpx.AsyncClient, origin: str, name: str, arguments: dict) -> types.CallToolResult:
    if name not in CONTRACT:
        return _failure(403, 'FORBIDDEN')
    submission = name == 'proposal_submit'
    body = {key: value for key, value in arguments.items() if key != 'idempotency_key'} if submission else arguments
    try:
        payload = _encode(body)
        if len(payload) > _MAX_BODY:
            return _failure(413, 'PAYLOAD_TOO_LARGE')
        if not INPUTS[name].is_valid(arguments) or (submission and _repeats_an_id(body)):
            return _failure(422, 'INVALID_PAYLOAD')
        if submission:
            payload = _encode(_sort_category_ids(body))
    except (ValueError, RecursionError):
        return _failure(422, 'INVALID_PAYLOAD')
    try:
        token = await asyncio.to_thread(read_key, origin)
    except ConfigurationError:
        return _failure(503, 'CREDENTIAL_STORE_UNAVAILABLE')
    if token is None:
        return _failure(401, 'KEY_NOT_CONFIGURED')
    if token.encode('ascii') in payload:
        return _failure(422, 'INVALID_PAYLOAD')
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json', 'Accept': 'application/json'}
    if submission:
        headers['Idempotency-Key'] = arguments['idempotency_key']
    request = httpx.Request('POST', origin + _TOOLS_PATH + name, headers=headers, content=payload)
    return await _send(client, request, name, token)


async def _send(client: httpx.AsyncClient, request: httpx.Request, name: str, token: str) -> types.CallToolResult:
    try:
        response = await client.send(request, follow_redirects=False)
        if response.status_code != 200:
            return _http_error(response)
        data = response.json()
        if not isinstance(data, dict) or token in json.dumps(data, ensure_ascii=True):
            return _failure(502, 'INVALID_RESPONSE')
        projected = project_output(name, data)
        return _result(projected) if projected is not None else _failure(502, 'INVALID_RESPONSE')
    except httpx.RequestError:
        return _failure(503, 'UNAVAILABLE')
    except (ValueError, RecursionError):
        return _failure(502, 'INVALID_RESPONSE')


async def serve(origin: str) -> None:
    server = Server('qarness-author-mcp', version=version('qarness-author-mcp'))

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:  # ruff:ignore[unused-async]
        return [
            types.Tool(
                name=name,
                description=_DESCRIPTIONS[name],
                inputSchema=shape['input'],
                outputSchema=shape['output'],
                annotations=types.ToolAnnotations(readOnlyHint=name != 'proposal_submit', destructiveHint=False),
            )
            for name, shape in CONTRACT.items()
        ]

    async with httpx.AsyncClient(
        verify=ssl.create_default_context(), trust_env=False, follow_redirects=False, timeout=15.0
    ) as client:

        @server.call_tool(validate_input=False)
        async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
            # Do not let the SDK format a validation exception with untrusted values.
            try:
                return await _invoke(client, origin, name, arguments)
            except Exception:
                return _failure(503, 'UNAVAILABLE')

        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())
