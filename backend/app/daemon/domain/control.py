"""Typed results of PC control message handling."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ControlReply:
    payload: dict[str, object]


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
