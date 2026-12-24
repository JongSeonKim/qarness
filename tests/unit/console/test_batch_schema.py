"""The batch request the console accepts."""

from pathlib import Path

import pytest
import yaml

from pydantic import ValidationError

from backend.app.console.schema.rounds import Batch

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/run_requests.yaml').read_text(encoding='utf-8')
)


@pytest.mark.parametrize(('name', 'valid', 'value'), _TABLES['batch_schema'])
def test_batch_input(name: str, *, valid: bool, value: dict) -> None:
    """Accept and refuse the request bodies the contract lists."""
    assert name == 'Batch'
    if valid:
        Batch.model_validate(value)
        return
    with pytest.raises(ValidationError):
        Batch.model_validate(value)
