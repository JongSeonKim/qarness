"""Keep temporary upload rounds within their space and forget them on startup."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from backend.core.evidence_uploads import EvidenceUploads

if TYPE_CHECKING:
    from pathlib import Path

_START = datetime(2026, 1, 1, tzinfo=UTC)


def _key(number: int) -> tuple[UUID, int, str]:
    return (UUID(int=number), 1, f's{number}')


def _when(seconds: int = 0) -> datetime:
    return _START + timedelta(seconds=seconds)


def test_starting_again_empties_the_folder_and_forgets_rounds(tmp_path: Path) -> None:
    """Clear files and rounds when the server keeps its temporary folder fresh."""
    uploads = EvidenceUploads(tmp_path)
    uploads.reset()
    key = _key(1)
    assert uploads.begin(key, round_no=1, upload_id='U1', declared=4, now=_when())
    assert uploads.append(key, round_no=1, upload_id='U1', index=0, data=b'ab', now=_when()) == 'ok'
    (tmp_path / 'stray').write_bytes(b'x')
    assert list(tmp_path.iterdir())

    uploads.reset()

    assert list(tmp_path.iterdir()) == []
    assert uploads.matches(key, round_no=1, upload_id='U1') is False
    assert uploads.read(key, round_no=1, upload_id='U1', now=_when()) is None


def test_the_rounds_respect_the_concurrent_and_total_space(tmp_path: Path) -> None:
    """Refuse a begin that exceeds the concurrent or total declared space."""
    concurrent = EvidenceUploads(tmp_path / 'a', max_concurrent=2, max_total_bytes=1000)
    concurrent.reset()
    one, two, three = _key(1), _key(2), _key(3)
    assert concurrent.begin(one, round_no=1, upload_id='U1', declared=10, now=_when())
    assert concurrent.begin(two, round_no=1, upload_id='U1', declared=10, now=_when())
    assert not concurrent.begin(three, round_no=1, upload_id='U1', declared=1, now=_when())
    assert concurrent.begin(one, round_no=2, upload_id='U2', declared=10, now=_when())

    total = EvidenceUploads(tmp_path / 'b', max_concurrent=4, max_total_bytes=100)
    total.reset()
    assert total.begin(one, round_no=1, upload_id='U1', declared=60, now=_when())
    assert total.begin(two, round_no=1, upload_id='U1', declared=40, now=_when())
    assert not total.begin(three, round_no=1, upload_id='U1', declared=1, now=_when())
    assert total.begin(one, round_no=2, upload_id='U2', declared=30, now=_when())
    assert not total.begin(three, round_no=1, upload_id='U1', declared=31, now=_when())
    assert total.begin(three, round_no=1, upload_id='U1', declared=30, now=_when())


def test_a_new_begin_drops_the_idle_rounds_only_when_it_needs_the_room(tmp_path: Path) -> None:
    """Drop an idle round only when a new begin needs its space."""
    uploads = EvidenceUploads(tmp_path, max_concurrent=2, max_total_bytes=1000, idle_seconds=300)
    uploads.reset()
    one, two, three, four = _key(1), _key(2), _key(3), _key(4)
    assert uploads.begin(one, round_no=1, upload_id='U1', declared=10, now=_when())
    assert uploads.begin(two, round_no=1, upload_id='U1', declared=10, now=_when())
    assert uploads.matches(two, round_no=1, upload_id='U1')
    # The second round is still used, so only the first is dropped to make room.
    assert uploads.read(two, round_no=1, upload_id='U1', now=_when(100)) == b''
    assert uploads.begin(three, round_no=1, upload_id='U1', declared=10, now=_when(300))
    assert not uploads.matches(one, round_no=1, upload_id='U1')
    assert uploads.matches(two, round_no=1, upload_id='U1')
    assert uploads.begin(four, round_no=1, upload_id='U1', declared=10, now=_when(400))
    assert not uploads.matches(two, round_no=1, upload_id='U1')
    assert uploads.matches(three, round_no=1, upload_id='U1')
    assert len([item for item in tmp_path.iterdir() if item.is_file()]) == 2


def test_chunks_arrive_once_in_order_within_the_file_limit(tmp_path: Path) -> None:
    """Accept ordered chunks up to the file limit and discard on request."""
    uploads = EvidenceUploads(tmp_path, max_file_bytes=8)
    uploads.reset()
    key = _key(1)
    assert uploads.begin(key, round_no=1, upload_id='U1', declared=8, now=_when())
    assert uploads.append(key, round_no=1, upload_id='U1', index=0, data=b'abcd', now=_when()) == 'ok'
    assert uploads.append(key, round_no=1, upload_id='U1', index=2, data=b'x', now=_when()) == 'conflict'
    assert uploads.append(key, round_no=1, upload_id='U2', index=1, data=b'efgh', now=_when()) == 'conflict'
    assert uploads.append(key, round_no=1, upload_id='U1', index=1, data=b'efgh', now=_when()) == 'ok'
    assert uploads.append(key, round_no=1, upload_id='U1', index=2, data=b'i', now=_when()) == 'conflict'
    assert uploads.read(key, round_no=1, upload_id='U1', now=_when()) == b'abcdefgh'

    uploads.discard(key, round_no=2)
    assert uploads.matches(key, round_no=1, upload_id='U1')
    uploads.discard(key, round_no=1, upload_id='U1')
    assert not uploads.matches(key, round_no=1, upload_id='U1')
    assert list(tmp_path.iterdir()) == []


def test_a_new_round_replaces_the_previous_temp_file(tmp_path: Path) -> None:
    """Replace the unfinished temporary file when a new round begins."""
    uploads = EvidenceUploads(tmp_path)
    uploads.reset()
    key = _key(1)
    assert uploads.begin(key, round_no=1, upload_id='U1', declared=5, now=_when())
    assert uploads.append(key, round_no=1, upload_id='U1', index=0, data=b'abc', now=_when()) == 'ok'
    assert len(list(tmp_path.iterdir())) == 1
    assert uploads.begin(key, round_no=2, upload_id='U2', declared=5, now=_when())
    assert len(list(tmp_path.iterdir())) == 1
    assert not uploads.matches(key, round_no=1, upload_id='U1')
    assert uploads.matches(key, round_no=2, upload_id='U2')
    assert uploads.read(key, round_no=2, upload_id='U2', now=_when()) == b''
