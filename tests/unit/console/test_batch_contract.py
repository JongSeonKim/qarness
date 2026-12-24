"""The bodies the run request screens send and why a connection refuses a batch."""

from pathlib import Path

import pytest
import yaml

from pydantic import ValidationError

from backend.app.console.domain import environment as judgement
from backend.app.console.schema.rounds import Batch, ChooseProfile, RoundCreate

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/run_requests.yaml').read_text(encoding='utf-8')
)


_BODIES = {'Batch': Batch, 'ChooseProfile': ChooseProfile, 'RoundCreate': RoundCreate}


@pytest.mark.parametrize(('name', 'valid', 'value'), _TABLES['schema'])
def test_request_body(name: str, *, valid: bool, value: dict) -> None:
    """Accept and refuse the request bodies the contract lists."""
    if valid:
        _BODIES[name].model_validate(value)
        return
    with pytest.raises(ValidationError):
        _BODIES[name].model_validate(value)


@pytest.mark.parametrize(
    ('state', 'awaiting_first_hello', 'code'),
    [(state, False, code) for state, code in _TABLES['connection'].items()]
    # A sign-in that waits for its first negotiation is one kind of unconfirmed connection.
    + [('unconfirmed', True, _TABLES['connection']['unconfirmed'])],
)
def test_a_connection_state_refuses_with_its_code(
    state: judgement.Connection, *, awaiting_first_hello: bool, code: str | None
) -> None:
    """A state without a code goes on to the isolation and the profile."""
    block = judgement.connection_block(state, awaiting_first_hello=awaiting_first_hello)

    assert (block and judgement.refusal_code(judgement.Execution('blocked', block))) == code
