from pathlib import Path

import pytest
import yaml

from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError

from backend.app.console.schema import accounts
from backend.core.health import ReadinessData

pytestmark = pytest.mark.unit

_CONTRACT = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'e05_account_web.yaml').read_text(encoding='utf-8')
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
}


@pytest.mark.parametrize(('schema', 'valid', 'payload'), _CONTRACT['web_cases'])
def test_account_web_schema_vectors(schema: str, *, valid: bool, payload: object) -> None:
    """Validate account wire shapes, including the declared schemas for the 5.2 author keys."""
    if schema in ('Issued', 'KeyStatus'):
        validator = Draft202012Validator(
            {'$ref': f'#/$defs/{schema}', '$defs': _CONTRACT['$defs']},
            format_checker=Draft202012Validator.FORMAT_CHECKER,
        )
        assert validator.is_valid(payload) is valid
        return

    adapter = TypeAdapter(_SCHEMAS[schema])
    if valid:
        adapter.validate_python(payload, by_alias=True, by_name=False)
    else:
        with pytest.raises(ValidationError):
            adapter.validate_python(payload, by_alias=True, by_name=False)
