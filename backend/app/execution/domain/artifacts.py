"""Which answer a file place gives, and the seal of the files a run stands on."""

import hashlib
import json

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type UploadState = Literal['pending', 'uploading', 'complete', 'failed']
type SlotPhase = Literal['before_result', 'open', 'closed_by_result', 'closed_by_server']
type SlotAnswer = Literal[
    'process',
    'stored',
    'conflict',
    'stale_dispatch',
    'pending',
    'failed',
    'unavailable',
]

SETTLED: tuple[str, ...] = ('registered', 'quarantined', 'missing')
UPLOAD_ANSWERS: Mapping[str, UploadState] = {
    'declared': 'pending',
    'uploading': 'uploading',
    'registered': 'complete',
    'quarantined': 'complete',
    'missing': 'failed',
}

_BEFORE_RESULT: Mapping[str, SlotAnswer] = {
    'artifacts.begin': 'conflict',
    'artifacts.chunk': 'conflict',
    'artifacts.finish': 'conflict',
    'artifacts.status': 'pending',
    'artifacts.fail': 'conflict',
}
_USED_OPEN: Mapping[str, SlotAnswer] = {
    'artifacts.begin': 'process',
    'artifacts.chunk': 'process',
    'artifacts.finish': 'process',
    'artifacts.status': 'stored',
    'artifacts.fail': 'process',
}
_USED_CLOSED: Mapping[str, SlotAnswer] = {
    'artifacts.begin': 'conflict',
    'artifacts.chunk': 'conflict',
    'artifacts.finish': 'stored',
    'artifacts.status': 'stored',
    'artifacts.fail': 'process',
}
_UNUSED: Mapping[str, SlotAnswer] = {
    'artifacts.begin': 'conflict',
    'artifacts.chunk': 'conflict',
    'artifacts.finish': 'conflict',
    'artifacts.status': 'failed',
    'artifacts.fail': 'failed',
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


def answer(*, listed: bool, phase: SlotPhase, op: str) -> SlotAnswer:
    """What an operation on a place answers when its file is not settled."""
    if phase == 'closed_by_server':
        return 'stale_dispatch'
    if phase == 'before_result':
        return _BEFORE_RESULT[op]
    return _USED_OPEN[op] if listed and phase == 'open' else _USED_CLOSED[op] if listed else _UNUSED[op]


def settled_answer(state: str, op: str) -> SlotAnswer:
    """What an operation answers once its file is registered, quarantined or missing."""
    if op in ('artifacts.begin', 'artifacts.chunk'):
        return 'conflict'
    if op in ('artifacts.finish', 'artifacts.status', 'artifacts.fail'):
        return 'stored'
    raise KeyError(op)


def seal_ready(termination: str, *, valid_output: bool, states: Mapping[str, str]) -> bool:
    """Whether a run may conclude now: its end was confirmed and every listed file is settled."""
    if termination != 'confirmed':
        return False
    waits = states if valid_output else {}
    return all(state in SETTLED for state in waits.values())


def seal_row(termination: str, change: str) -> bool:
    """Whether ending this way leaves a seal row."""
    return termination == 'confirmed' and change in ('verdict_sealed', 'stop_verified', 'ended_without_verdict')


def seal_manifest(items: Sequence[Mapping[str, object]]) -> tuple[list[dict[str, object]], bytes]:
    """The seal items in artifact ID code point order and the SHA-256 of their canonical JSON."""
    ordered = [dict(item) for item in sorted(items, key=lambda item: str(item['artifact_id']))]
    canonical = json.dumps(ordered, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return ordered, hashlib.sha256(canonical).digest()


def seal_text(items: Sequence[Mapping[str, object]]) -> str:
    ordered = sorted((dict(item) for item in items), key=lambda item: str(item['artifact_id']))
    return json.dumps(ordered, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
