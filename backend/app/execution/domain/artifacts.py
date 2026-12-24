"""Which answer a file place gives, and the seal of the files a run stands on."""

import hashlib
import json

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type UploadState = Literal['pending', 'uploading', 'complete', 'failed']
type SlotPhase = Literal['before_result', 'open', 'closed_by_result', 'closed_by_server']

SETTLED: tuple[str, ...] = ('registered', 'quarantined', 'missing')
UPLOAD_ANSWERS: Mapping[str, UploadState] = {
    'declared': 'pending',
    'uploading': 'uploading',
    'registered': 'complete',
    'quarantined': 'complete',
    'missing': 'failed',
}


def upload_state(state: str) -> UploadState:
    """The PC's name for the stored state of a file place."""
    return UPLOAD_ANSWERS[state]


def phase(*, closed: bool, result_accepted: bool, has_pending: bool) -> SlotPhase:
    """Whether the offer is before its result, open, closed by its result, or closed by the server."""
    if closed:
        if not result_accepted or has_pending:
            return 'closed_by_server'
        return 'closed_by_result'
    return 'open' if result_accepted else 'before_result'


def seal_row(termination: str, change: str) -> bool:
    """Whether ending this way leaves a seal row."""
    return termination == 'confirmed' and change in ('verdict_sealed', 'stop_verified', 'ended_without_verdict')


def seal_manifest(items: Sequence[Mapping[str, object]]) -> tuple[list[dict[str, object]], bytes]:
    """The seal items in artifact ID code point order and the SHA-256 of their canonical JSON."""
    ordered = [dict(item) for item in sorted(items, key=lambda item: str(item['artifact_id']))]
    canonical = json.dumps(ordered, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return ordered, hashlib.sha256(canonical).digest()
