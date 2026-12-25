"""Judge secrets in text and evidence files by the contract's own rows."""

from typing import TYPE_CHECKING

import pytest

from backend.app.execution.domain import evidence
from tests.support.contract_tables import EVIDENCE
from tests.support.evidence_files import file_content, joined, sample_png

if TYPE_CHECKING:
    from typing import Any, Literal


@pytest.mark.parametrize(('kind', 'parts', 'masked'), EVIDENCE['secret_texts'])
def test_a_secret_in_text_is_found_and_masked(
    kind: str | None, parts: list[str | dict[str, Any]], masked: str | None
) -> None:
    """Mask each secret as the contract table writes and leave the rest as it was."""
    text = joined(parts)
    expected = text if masked is None else masked

    assert evidence.mask_text(text) == expected
    assert evidence.mask_text(expected) == expected
    if text:
        assert evidence.classify_file('txt', text.encode()) == evidence.FileVerdict(
            'quarantined' if kind else 'registered', kind
        )


@pytest.mark.parametrize(('form', 'spec', 'state', 'reason', 'answer'), EVIDENCE['evidence_files'])
def test_a_file_is_classified_as_the_table_says(
    form: evidence.FileForm,
    spec: Any,
    state: evidence.FileState,
    reason: str | None,
    answer: str,
) -> None:
    """Report only the state and the reason or kind code, and the answer a PC reads from it."""
    verdict = evidence.classify_file(form, file_content(spec))

    assert verdict == evidence.FileVerdict(state, reason)
    assert evidence.UPLOAD_ANSWERS[verdict.state] == answer


@pytest.mark.parametrize(('last', 'state', 'reason'), [(0, 'registered', None), (1, 'quarantined', 'unchecked')])
def test_compressed_texts_share_one_limit_for_the_file(
    last: int, state: evidence.FileState, reason: str | None
) -> None:
    """Add up what the compressed chunks of one file inflate to, whichever kind they are."""
    half = 524288
    meta = [['zTXt', 'a', [{'s': 'a', 'n': half}]], ['iTXtz', 'b', [{'s': 'a', 'n': half + last}]]]

    assert evidence.classify_file('png', sample_png(meta)) == evidence.FileVerdict(state, reason)


def test_nothing_is_inflated_once_the_file_limit_is_passed() -> None:
    """Leave a later stream unopened, so that even a broken one is not found to be damaged."""
    meta = [['zTXt', 'a', [{'s': 'a', 'n': 524288}]], ['zTXt', 'b', [{'s': 'a', 'n': 524289}]]]

    verdict = evidence.classify_file('png', sample_png(meta, damage='bad_ztxt'))

    assert verdict == evidence.FileVerdict('quarantined', 'unchecked')


@pytest.mark.parametrize(('declared', 'received', 'outcome'), EVIDENCE['evidence_sizes'])
def test_size_decides_whether_a_file_is_checked(
    declared: int, received: int, outcome: Literal['check', 'conflict']
) -> None:
    """Check the file only when the bytes received are the bytes the upload declared."""
    assert evidence.check_size(declared, received) == outcome


@pytest.mark.parametrize(('sent', 'stored'), EVIDENCE['pc_fail_reasons'])
def test_a_pc_fail_reason_is_stored_only_when_it_is_a_code(sent: str, stored: str) -> None:
    """Keep a code-shaped reason and replace anything else with the reported one."""
    assert evidence.pc_fail_reason(sent) == stored
