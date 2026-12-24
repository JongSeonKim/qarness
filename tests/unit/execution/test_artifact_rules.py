"""Seals and endings from the contract's tables."""

import json

from typing import Any

import pytest

from backend.app.execution.domain import artifacts, results
from tests.support.contract_tables import EVIDENCE


@pytest.mark.parametrize(('items', 'body', 'digest'), EVIDENCE['seals'])
def test_a_seal_orders_items_by_artifact_id_and_hashes_their_canonical_json(
    items: list[dict[str, Any]], body: str, digest: str
) -> None:
    """Order seal items by artifact ID and hash their canonical JSON."""
    ordered, manifest_hash = artifacts.seal_manifest(items)

    assert json.dumps(ordered, sort_keys=True, separators=(',', ':'), ensure_ascii=False) == body
    assert manifest_hash.hex() == digest


@pytest.mark.parametrize(('termination', 'change', 'expected'), EVIDENCE['seal_rows'])
def test_an_end_keeps_a_seal_as_the_table_says(
    termination: str,
    change: str,
    expected: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Keep a seal row only for a confirmed ending change."""
    assert artifacts.seal_row(termination, change) is expected


@pytest.mark.parametrize(
    (
        'stop_requested',
        'producer',
        'observed',
        'state',
        'reason',
        'valid_output',
        'listed',
        'waits',
        'expected',
    ),
    EVIDENCE['judgements'],
)
def test_an_end_gets_its_verdict_or_cause_in_the_contract_order(
    stop_requested: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    producer: str,
    observed: str | None,
    state: str,
    reason: str | None,
    valid_output: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    listed: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    waits: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    expected: str,
) -> None:
    """Pick the verdict or cause in the contract's precedence order."""
    judgment = results.judge(
        stop_requested=stop_requested,
        producer=producer,
        assigned_provider='claude_code',
        observed_model=observed,
        requested_model='alpha',
        state=state,
        reason=reason,
        valid_output=valid_output,
        verdict='PASS' if valid_output else None,
        summary='summary',
    )
    actual = 'verdict' if judgment.verdict is not None else judgment.cause
    usable = results.usable_output(producer=producer, assigned_provider='claude_code', valid_output=valid_output)
    assert actual == expected
    assert (usable and listed) == waits
