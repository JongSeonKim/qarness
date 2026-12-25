"""When a change to a person's work or slots is signalled, and which slot observations can be shown."""

from datetime import datetime
from typing import Any

import pytest

from pydantic import ValidationError

from backend.app.console.domain.environment import SlotState, SlotUse
from backend.app.console.domain.workload import Cause, signal_for, slot_causes
from backend.app.console.schema.environment import Slots
from tests.support.contract_tables import WORKLOAD

pytestmark = pytest.mark.unit


def _state(observation: dict[str, Any] | None) -> SlotState | None:
    if observation is None:
        return None
    providers = {
        name: None if use is None else SlotUse(use['used'], use['total'])
        for name, use in observation['byProvider'].items()
    }
    pc = SlotUse(observation['used'], observation['total'])
    return SlotState(pc=pc, providers=providers, observed_at=datetime.fromisoformat(observation['observedAt']))


@pytest.mark.parametrize(('changes', 'popover_open', 'impact', 'query'), WORKLOAD['workload_events'])
def test_one_transactions_changes_make_at_most_one_signal(
    changes: list[Cause], *, popover_open: bool, impact: str | None, query: str | None
) -> None:
    """Send the summary when any total changes, else the detail, else nothing."""
    signal = signal_for(changes)

    assert (signal and signal.impact) == impact


@pytest.mark.parametrize(('before', 'after', 'impact'), WORKLOAD['workload_slot_changes'])
def test_only_a_different_slot_count_is_signalled(
    before: dict[str, Any] | None, after: dict[str, Any] | None, impact: str | None
) -> None:
    """Ignore how recent an observation is."""
    signal = signal_for(slot_causes(_state(before), _state(after)))

    assert (signal and signal.impact) == impact


@pytest.mark.parametrize(('observation', 'valid'), WORKLOAD['workload_slot_observation'])
def test_slots_are_shown_only_with_the_time_they_were_observed(observation: dict[str, Any], *, valid: bool) -> None:
    """Accept providers that do not add up to the PC's total."""
    if valid:
        Slots.model_validate(observation)
    else:
        with pytest.raises(ValidationError):
            Slots.model_validate(observation)
