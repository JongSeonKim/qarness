"""Typed results of PC control message handling."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


@dataclass(frozen=True, slots=True)
class ControlReply:
    payload: dict[str, object]
    # The session the request was served in, so that a closing WebSocket can name it.
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class ControlPlainError:
    status: int
    code: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class ControlClose:
    code: int


type ControlOutcome = ControlReply | ControlPlainError | ControlClose
type ControlTransport = Literal['http', 'ws']


def choose_updates[T, K](items: Sequence[T], *, identity: Callable[[T], K], limit: int) -> list[T]:
    """Keep the first item for each identity, then at most ``limit`` items, before looking any up."""
    seen: set[K] = set()
    chosen: list[T] = []
    for item in items:
        mark = identity(item)
        if mark in seen:
            continue
        if len(chosen) == limit:
            break
        seen.add(mark)
        chosen.append(item)
    return chosen
