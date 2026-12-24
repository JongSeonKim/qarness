"""Reuse the standard integration app and the read-only evidence client in each pytest worker."""

from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING

import pytest

from starlette.datastructures import State

from backend.core import registrar, storage

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from botocore.model import OperationModel
    from fastapi import FastAPI
    from mypy_boto3_s3 import S3Client


def _require_evidence_read(model: OperationModel, **_kwargs: object) -> None:
    if model.name != 'GetObject':
        raise ValueError('The shared test evidence client only reads objects')


@pytest.fixture(scope='session')
def worker_evidence_client() -> Generator[S3Client]:
    """Share the transport for real marker reads and keep the shared bucket read-only."""
    client = storage.create_evidence_client(registrar.settings)
    assert client is not None
    client.meta.events.register('before-call.s3', _require_evidence_read)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(scope='session')
def worker_upload_client() -> Generator[S3Client]:
    """Share a transport that may upload test evidence objects."""
    client = storage.create_upload_client(registrar.settings)
    assert client is not None
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def fresh_http_app(worker_evidence_client: S3Client, worker_upload_client: S3Client) -> Callable[[], FastAPI]:
    """Assemble an independent HTTP app for route or middleware configuration tests.

    Lifespan tests own their client and call register_app directly.
    """
    return partial(
        registrar.register_app,
        evidence_client=worker_evidence_client,
        upload_client=worker_upload_client,
    )


class WorkerConsoleApp:
    """Reuse routes and middleware declarations across independent client scopes."""

    def __init__(self, app: FastAPI, evidence_client: S3Client, upload_client: S3Client) -> None:
        self._app = app
        self._evidence_client = evidence_client
        self._upload_client = upload_client
        self._clients = 0

    @contextmanager
    def borrow(self) -> Generator[FastAPI]:
        """Share one app among simultaneous clients and reset it after the last client closes."""
        app = self._app
        self._clients += 1
        try:
            if self._clients == 1:
                registrar.configure_app_state(
                    app,
                    evidence_client=self._evidence_client,
                    upload_client=self._upload_client,
                )
            yield app
        finally:
            self._clients -= 1
            if not self._clients:
                app.state = State()
                app.dependency_overrides.clear()
                app.middleware_stack = None
                app.openapi_schema = None


@pytest.fixture(scope='session')
def worker_console_app(worker_evidence_client: S3Client, worker_upload_client: S3Client) -> WorkerConsoleApp:
    """Assemble the standard console once, before test-specific configuration or overrides."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(registrar, 'register_logger', lambda: None)
        app = registrar.register_app(evidence_client=worker_evidence_client, upload_client=worker_upload_client)
    return WorkerConsoleApp(app, worker_evidence_client, worker_upload_client)
