from pathlib import Path

import pytest
import yaml

from jsonschema import Draft202012Validator, FormatChecker

from backend.app.console.schema.environment import EnvironmentView

pytestmark = pytest.mark.unit
_FIXTURES = Path(__file__).parents[2] / 'fixtures' / 'contracts'
_CASES = [
    (valid, payload)
    for name, valid, payload in yaml.safe_load((_FIXTURES / 'environment.yaml').read_text(encoding='utf-8'))['cases']
    if name == 'ConsoleView'
]
_VIEWS = [payload for valid, payload in _CASES if valid]
_CONTRACT = yaml.safe_load((_FIXTURES / 'environment-contract.yaml').read_text(encoding='utf-8'))
_SCHEMA = Draft202012Validator(
    {'$defs': _CONTRACT['$defs'], '$ref': '#/$defs/ConsoleView'}, format_checker=FormatChecker()
)


@pytest.mark.parametrize('payload', _VIEWS)
def test_contract_views_round_trip_on_the_wire(payload: dict[str, object]) -> None:
    """Accept every valid console view of the contract and write it back unchanged."""
    view = EnvironmentView.model_validate(payload)
    assert view.model_dump(mode='json', by_alias=True, exclude_unset=True) == payload


@pytest.mark.parametrize(('valid', 'payload'), _CASES)
def test_the_contract_schema_judges_its_console_views(valid: bool, payload: dict[str, object]) -> None:  # ruff:ignore[boolean-type-hint-positional-argument]
    """Keep the schema that server responses are checked against as strict as the contract's examples."""
    assert _SCHEMA.is_valid(payload) is valid
