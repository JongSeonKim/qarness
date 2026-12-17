from pathlib import Path

import pytest
import yaml

from pydantic import TypeAdapter, ValidationError

from backend.app.console.schema import accounts, author_keys
from backend.core.health import ReadinessData

pytestmark = pytest.mark.unit

_CONTRACT = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'account_web.yaml').read_text(encoding='utf-8')
)
_SCHEMAS = {
    'Ready': ReadinessData,
    'Password': accounts.NewPassword,
    'CreateUser': accounts.CreateUser,
    'ReissuePassword': accounts.ReissuePassword,
    'TemporaryPassword': accounts.TemporaryPassword,
    'Users': list[accounts.User],
    'Login': accounts.Login,
    'LoginResult': accounts.LoginResult,
    'Me': accounts.CurrentUser,
    'ChangePassword': accounts.ChangeTemporaryPassword | accounts.ChangeOwnPassword,
    'ChangeTemporaryPassword': accounts.ChangeTemporaryPassword,
    'ChangeOwnPassword': accounts.ChangeOwnPassword,
    'Issued': author_keys.Issued,
    'KeyStatus': author_keys.KeyStatus | None,
    'CurrentKey': author_keys.CurrentKey,
}


@pytest.mark.parametrize(('schema', 'valid', 'payload'), _CONTRACT['web_cases'])
def test_account_web_schema_vectors(schema: str, *, valid: bool, payload: object) -> None:
    """Validate account wire shapes, including the declared author key schemas."""
    adapter = TypeAdapter(_SCHEMAS[schema])
    if valid:
        adapter.validate_python(payload, by_alias=True, by_name=False)
    else:
        with pytest.raises(ValidationError):
            adapter.validate_python(payload, by_alias=True, by_name=False)
