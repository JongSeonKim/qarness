import json

from base64 import urlsafe_b64encode
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml

from backend.app.console.domain import stream

pytestmark = pytest.mark.unit

_CONTRACT = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/change_stream.yaml').read_text(encoding='utf-8')
)


@pytest.mark.parametrize('row', _CONTRACT['stream_resume'])
def test_resume_decision(row: list) -> None:
    """Decide one scope as the contract table does, whose oldest row is the oldest kept at all."""
    matches, after, oldest, head, expected = row
    later = None if oldest is None or after >= head else max(oldest, after + 1)
    assert stream.resume(matches=matches, after=after, oldest=later, head=head) == expected


@pytest.mark.parametrize('project', [None, uuid4()])
def test_cursor_round_trip(project: UUID | None) -> None:
    """A cursor reads back as it was written."""
    cursor = stream.Cursor(uuid4(), project, 7, 2**62)
    text = stream.encode(cursor)
    assert stream.decode(text) == cursor


@pytest.mark.parametrize(
    'values',
    [
        'not json',
        [uuid4().hex, None, 1],
        ['not-a-uuid', None, 1, 1],
        [uuid4().hex, 5, 1, 1],
        [uuid4().hex, None, -1, 1],
        [uuid4().hex, None, 1, True],
        [uuid4().hex, None, 1, 2**63],
    ],
)
def test_text_the_server_did_not_issue_is_no_cursor(values: object) -> None:
    """Malformed positions are refused rather than queried."""
    text = urlsafe_b64encode(json.dumps(values).encode()).decode().rstrip('=')
    assert stream.decode(text) is None
