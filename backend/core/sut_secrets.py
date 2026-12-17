import asyncio
import json

from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request

from backend.app.catalog.service import projects

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path
    from uuid import UUID


def _verify(directory: Path, version: UUID, expected: dict[str, str]) -> UUID:
    try:
        with (directory / f'sut_{version}').open('rb') as source:
            document = json.loads(source.read(65_537))
        if isinstance(document, dict) and all(document.get(key) == value for key, value in expected.items()):
            credentials = document.get('credentials')
            keys = ('username', 'password') if expected['kind'] == 'account' else ('apiKey',)
            if isinstance(credentials, dict) and all(
                isinstance(credentials.get(key), str) and credentials[key] for key in keys
            ):
                return version
    except OSError, ValueError:
        pass
    raise projects.InvalidSutReferenceError


async def resolve(
    directory: Path, versions: dict[str, UUID], instance_id: str, project_id: UUID, target: projects.Target
) -> UUID:
    alias = target.test_account_ref
    version = versions.get(alias.removeprefix('secret://')) if alias is not None else None
    if version is None:
        raise projects.InvalidSutReferenceError
    return await asyncio.to_thread(
        _verify,
        directory,
        version,
        {
            'instanceId': instance_id,
            'projectId': str(project_id),
            'targetName': target.name,
            'url': target.url,
            'kind': target.kind,
            'version': str(version),
        },
    )


type SutResolver = Callable[[UUID, projects.Target], Awaitable[UUID]]


def get_sut_resolver(request: Request) -> SutResolver:
    return request.app.state.resolve_sut_secret


CurrentSutResolver = Annotated[SutResolver, Depends(get_sut_resolver)]
