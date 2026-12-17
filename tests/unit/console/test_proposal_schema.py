from pathlib import Path

import pytest
import yaml

from pydantic import TypeAdapter, ValidationError

from backend.app.console.schema.proposals import DecisionResult, Proposal, ProposalDecision, ProposalList, ProposalQuery
from backend.common.response.contract_error import ContractError

pytestmark = pytest.mark.unit

_VECTORS = yaml.safe_load(
    (Path(__file__).parents[2] / 'fixtures' / 'contracts' / 'proposal_decisions.yaml').read_text(encoding='utf-8')
)
_TYPES = {
    'Error': ContractError,
    'Proposal': Proposal,
    'ProposalList': ProposalList,
    'ProposalQuery': ProposalQuery,
    'ProposalDecision': ProposalDecision,
    'DecisionResult': DecisionResult,
}


@pytest.mark.parametrize(('name', 'valid', 'value'), _VECTORS['cases'])
def test_proposal_contract_schema(name: str, *, valid: bool, value: dict) -> None:
    """Validate the planning examples with the actual request and response types."""
    adapter = TypeAdapter(_TYPES[name])
    if valid:
        adapter.validate_python(value)
    else:
        with pytest.raises(ValidationError):
            adapter.validate_python(value)


@pytest.mark.parametrize(('size', 'valid'), _VECTORS['reason_lengths'])
def test_rejection_reason_code_points(size: int, *, valid: bool) -> None:
    """Measure the trimmed reason in Unicode code points, including supplementary characters."""
    adapter = TypeAdapter(ProposalDecision)
    reason = '🧪' * size
    payload = {'decision': 'reject', 'reason': f'  {reason}  '}
    if valid:
        result = adapter.validate_python(payload)
        assert result.decision == 'reject' and result.reason == reason
    else:
        with pytest.raises(ValidationError):
            adapter.validate_python(payload)
