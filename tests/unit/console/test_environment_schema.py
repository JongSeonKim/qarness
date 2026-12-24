from pathlib import Path

import pytest
import yaml

from backend.app.console.schema.environment import EnvironmentView

pytestmark = pytest.mark.unit
_FIXTURES = Path(__file__).parents[2] / 'fixtures' / 'contracts'
_VIEWS = [
    payload
    for name, valid, payload in yaml.safe_load((_FIXTURES / 'environment.yaml').read_text(encoding='utf-8'))['cases']
    if name == 'ConsoleView' and valid
]


@pytest.mark.parametrize('payload', _VIEWS)
def test_contract_views_round_trip_on_the_wire(payload: dict[str, object]) -> None:
    """Accept every valid console view of the contract and write it back unchanged."""
    view = EnvironmentView.model_validate(payload)
    assert view.model_dump(mode='json', by_alias=True, exclude_unset=True) == payload
