from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest

from argon2 import extract_parameters
from pydantic import SecretStr

from backend.app.user.security.session import RequireOrigin
from backend.app.user.service import passwords
from backend.core import registrar, storage
from backend.core.entry_gate import EntryState
from backend.core.system_checks import CheckResult
from tests.support.console_accounts import API, assert_contract_error

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

    from tests.fixtures.web import WorkerConsoleApp

pytestmark = pytest.mark.integration


async def test_reused_console_app_isolates_each_client_scope(
    worker_console_app: WorkerConsoleApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reuse routing while refreshing app state, overrides, middleware instances and schema cache."""
    ready = AsyncMock(return_value=EntryState.READY)
    origin_check = RequireOrigin.dependency
    assert origin_check is not None
    with monkeypatch.context() as patch:
        patch.setattr(registrar.settings, 'JWT_SIGNING_KEY', SecretStr('fixture-signing-key'))
        with worker_console_app.borrow() as first:
            assert first.state.audit_cursor_settings.cursor_key == b'fixture-signing-key'
            first.state.system_context.checks.storage = CheckResult(datetime.now(UTC), None, 'unreachable')
            first.state.previous_test_only = True
            first.state.read_entry_state = ready
            first.dependency_overrides[origin_check] = lambda: None
            first.openapi_schema = {'previousTest': True}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=first), base_url='http://test') as client:
                assert_contract_error(await client.post(f'{API}/login', json={}), 422, 'INVALID_PAYLOAD')
            first_stack = first.middleware_stack
            assert first_stack is not None

    with worker_console_app.borrow() as second:
        assert second is first
        assert second.state.system_context.checks.storage is None
        assert not hasattr(second.state, 'previous_test_only')
        assert second.state.read_entry_state is not ready
        assert second.state.audit_cursor_settings.cursor_key != b'fixture-signing-key'
        assert second.dependency_overrides == {}
        assert second.openapi_schema is None
        second.state.read_entry_state = ready
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=second), base_url='http://test') as client:
            assert_contract_error(await client.post(f'{API}/login', json={}), 403, 'ORIGIN_MISMATCH')
        assert second.middleware_stack is not first_stack


@pytest.mark.usefixtures('postgres_enabled')
async def test_reused_evidence_client_cannot_mutate_the_shared_bucket(
    worker_console_app: WorkerConsoleApp, worker_evidence_client: S3Client
) -> None:
    """Read the real marker on both sides of a scope and refuse writes before they reach storage."""
    config = registrar.settings
    with worker_console_app.borrow() as first:
        assert first.state.evidence_client is worker_evidence_client
        await storage.check_evidence_storage(worker_evidence_client, config.S3_BUCKET, config.INSTANCE_ID)
        with pytest.raises(ValueError, match='only reads objects'):
            worker_evidence_client.put_object(
                Bucket=config.S3_BUCKET,
                Key=storage.EVIDENCE_INSTANCE_MARKER,
                Body=b'other-instance',
                IfNoneMatch='*',
            )

    with worker_console_app.borrow() as second:
        assert second.state.evidence_client is worker_evidence_client
        await storage.check_evidence_storage(worker_evidence_client, config.S3_BUCKET, config.INSTANCE_ID)


async def test_integration_password_hash_uses_lightweight_argon2() -> None:
    """Exercise actual Argon2 hashing and verification with the integration-only profile."""
    value = 'Fixture password 7'
    encoded = await passwords.hash_password(value)
    params = extract_parameters(encoded)
    assert (params.time_cost, params.memory_cost, params.parallelism) == (1, 8, 1)
    assert await passwords.verify_password(value, encoded)
    assert not await passwords.verify_password('different fixture value', encoded)
