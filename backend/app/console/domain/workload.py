"""What signals a change to a person's work list or slots, and why a queued piece of work waits for a slot."""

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

# What changes the totals the closed chip shows, and what only the opened list shows.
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
# What changes which work is listed or in which order, so that an issued page key no longer fits.
_REORDER: frozenset[Cause] = frozenset({'membership', 'state', 'access'})


@dataclass(frozen=True, slots=True)
class Signal:
    impact: Impact
    reorder: bool


def signal_for(causes: Collection[Cause]) -> Signal | None:
    """The one signal of everything a transaction changed for a person, or nothing when nothing reads differently."""
    reorder = not _REORDER.isdisjoint(causes)
    if not _SUMMARY.isdisjoint(causes):
        return Signal('summary', reorder)
    return None if _DETAIL.isdisjoint(causes) else Signal('detail', reorder)


def slot_causes(before: SlotState | None, after: SlotState | None) -> set[Cause]:
    """What differs between two readings of the slots; how recent each was observed is no difference."""
    if before is None or after is None:
        return set() if before is after else {'slots'}
    causes: set[Cause] = set()
    if before.pc != after.pc:
        causes.add('slots')
    if before.providers != after.providers:
        causes.add('provider_slots')
    return causes


def slot_scope(slots: SlotState | None, provider: WebProvider) -> SlotScope:
    """Which limit is reached for work of this provider, as far as the current observation says."""
    if slots is None:
        return 'unknown'
    selected = slots.providers[provider]
    provider_full = selected is not None and selected.full
    if slots.pc.full:
        return 'both' if provider_full else 'pc'
    return 'provider' if provider_full else 'unknown'
