from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Collection

    from backend.app.console.domain.environment import SlotState, WebProvider

type Impact = Literal['summary', 'detail']
type Cause = Literal[
    'membership',
    'state',
    'reserved',
    'slots',
    'provider_slots',
    'connection',
    'generation',
    'access',
    'phase',
    'step',
    'wait_reason',
    'label',
]
type SlotScope = Literal['pc', 'provider', 'both', 'unknown']

_SUMMARY: frozenset[Cause] = frozenset({
    'membership',
    'state',
    'reserved',
    'slots',
    'provider_slots',
    'connection',
    'generation',
    'access',
})
_DETAIL: frozenset[Cause] = frozenset({'phase', 'step', 'wait_reason', 'label'})
# These changes invalidate page keys because the same position can now refer to different work.
_REORDER: frozenset[Cause] = frozenset({'membership', 'state', 'access'})


@dataclass(frozen=True, slots=True)
class Signal:
    impact: Impact
    reorder: bool


def signal_for(causes: Collection[Cause]) -> Signal | None:
    reorder = not _REORDER.isdisjoint(causes)
    if not _SUMMARY.isdisjoint(causes):
        return Signal('summary', reorder)
    return None if _DETAIL.isdisjoint(causes) else Signal('detail', reorder)


def slot_causes(before: SlotState | None, after: SlotState | None) -> set[Cause]:
    if before is None or after is None:
        return set() if before is after else {'slots'}
    causes: set[Cause] = set()
    if before.pc != after.pc:
        causes.add('slots')
    if before.providers != after.providers:
        causes.add('provider_slots')
    return causes


def slot_scope(slots: SlotState | None, provider: WebProvider) -> SlotScope:
    if slots is None:
        return 'unknown'
    selected = slots.providers[provider]
    provider_full = selected is not None and selected.full
    if slots.pc.full:
        return 'both' if provider_full else 'pc'
    return 'provider' if provider_full else 'unknown'
