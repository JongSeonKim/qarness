from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

type RejectionKind = Literal['legacy_cookie', 'author_credential', 'database_instance', 'evidence_bucket']
type Phase = Literal['first', 'repeat', 'suppressed']
type Coverage = Literal['verified', 'open', 'pending', 'suppressed', 'unverified']
type Purpose = Literal['quiet', 'denial_probe']
type Occurrence = Literal['zero', 'present', 'unknown']
type Verdict = Literal['pass', 'fail', 'hold']

TARGETS: dict[RejectionKind, str] = {
    'legacy_cookie': 'web_session',
    'author_credential': 'author_api',
    'database_instance': 'controller_db',
    'evidence_bucket': 'evidence_store',
}


@dataclass(frozen=True, slots=True)
class RejectionRecord:
    kind: RejectionKind
    request_id: UUID
    window_start: datetime
    window_end: datetime
    phase: Phase
    checked_at: datetime
    count: int | None

    @property
    def target(self) -> str:
        return TARGETS[self.kind]


def assess_coverage(purpose: Purpose, coverage: Coverage, *, first: bool, crossed: bool) -> tuple[Occurrence, Verdict]:
    observed: Occurrence = 'present' if first else 'zero' if coverage == 'verified' else 'unknown'
    expected = 'zero' if purpose == 'quiet' else 'present'
    if crossed or observed not in (expected, 'unknown'):
        return observed, 'fail'
    return observed, 'pass' if coverage == 'verified' else 'hold'
