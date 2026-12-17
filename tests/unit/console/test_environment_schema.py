from pathlib import Path

import pytest
import yaml

from pydantic import ValidationError

from backend.app.console.schema.environment import InstallOption

pytestmark = pytest.mark.unit
_PAYLOADS = [
    (valid, payload)
    for _, valid, payload in yaml.safe_load(
        (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'environment.yaml').read_text(encoding='utf-8')
    )['cases']
]


@pytest.mark.parametrize(('valid', 'payload'), _PAYLOADS)
def test_install_option_wire_vectors(*, valid: bool, payload: dict[str, object]) -> None:
    """Validate installation option payloads and round-trip the environment version on the wire."""
    if valid:
        assert InstallOption.model_validate(payload).model_dump(mode='json', by_alias=True) == payload
    else:
        with pytest.raises(ValidationError):
            InstallOption.model_validate(payload)
