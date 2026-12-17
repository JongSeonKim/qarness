from unittest.mock import Mock

import httpx
import pytest

from fastapi import FastAPI, Response

from backend.app.console.api.v1.accounts.contract import AccountRoute
from tests.support.isolation_contract import CASES

pytestmark = pytest.mark.api


@pytest.mark.parametrize(('status', 'path', 'cookies', 'authorization', 'expected'), CASES['isolation_credentials'])
async def test_credential_report_vectors(
    status: int, path: str, cookies: list[str], *, authorization: bool, expected: list[str]
) -> None:
    """Use the real response boundary even for author responses supplied by the future 5.2 handlers."""
    app = FastAPI()
    app.router.route_class = AccountRoute
    report = Mock()
    app.state.report_isolation = report

    @app.get(path)
    async def endpoint() -> Response:
        return Response(status_code=status)

    headers = {'Cookie': '; '.join(f'{name}=synthetic' for name in cookies)} if cookies else {}
    if authorization:
        headers['Authorization'] = 'Bearer fixture'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get(path, headers=headers)
    assert response.status_code == status
    assert [call.args[0] for call in report.call_args_list] == expected
