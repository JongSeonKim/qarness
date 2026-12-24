"""File place answers, seals and endings from the contract's tables."""

import json

from pathlib import Path
from typing import Any

import pytest
import yaml

from backend.app.execution.domain import artifacts, results

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/evidence.yaml').read_text(encoding='utf-8')
)


@pytest.mark.parametrize(('termination', 'valid_output', 'states', 'expected'), _TABLES['seal_ready'])
def test_a_run_may_seal_when_its_end_is_confirmed_and_its_files_are_settled(
    termination: str,
    valid_output: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    states: dict[str, str],
    expected: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
) -> None:
    """Allow a seal only for a confirmed end whose listed files are settled."""
    assert artifacts.seal_ready(termination, valid_output=valid_output, states=states) is expected


@pytest.mark.parametrize(('listed', 'phase', 'op', 'expected'), _TABLES['artifact_requests'])
def test_an_artifact_request_answers_as_the_table_says(
    listed: bool,  # ruff:ignore[boolean-type-hint-positional-argument]
    phase: artifacts.SlotPhase,
    op: str,
    expected: str,
) -> None:
    """Answer each artifact request according to its listed slot and phase."""
    assert artifacts.answer(listed=listed, phase=phase, op=op) == expected


@pytest.mark.parametrize(('state', 'op', 'expected'), _TABLES['settled_files'])
def test_a_settled_file_keeps_its_answer(state: str, op: str, expected: str) -> None:
    """Keep the stored answer for a settled file place."""
    answer = artifacts.settled_answer(state, op)
    actual = 'conflict' if answer == 'conflict' else artifacts.upload_state(state)
    assert actual == expected


@pytest.mark.parametrize(('items', 'body', 'digest'), _TABLES['seals'])
def test_a_seal_orders_items_by_artifact_id_and_hashes_their_canonical_json(
    items: list[dict[str, Any]], body: str, digest: str
) -> None:
    """Order seal items by artifact ID and hash their canonical JSON."""
    ordered, manifest_hash = artifacts.seal_manifest(items)

    assert artifacts.seal_text(items) == body
    assert json.dumps(ordered, sort_keys=True, separators=(',', ':'), ensure_ascii=False) == body
    assert manifest_hash.hex() == digest


@pytest.mark.parametrize(('termination', 'change', 'expected'), _TABLES['seal_rows'])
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
    _TABLES['judgements'],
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
