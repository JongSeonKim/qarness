from dataclasses import dataclass
from uuid import UUID  # ruff:ignore[typing-only-standard-library-import]

OPEN_STATUSES = ('waiting', 'running')


@dataclass(frozen=True, slots=True)
class Latest:
    attempt_no: int
    status: str
    run_id: UUID
    requester_id: UUID


def next_attempt(latest: Latest | None, expected_attempt_no: int) -> int | None:
    if latest is None:
        return 1 if expected_attempt_no == 0 else None
    if latest.attempt_no != expected_attempt_no or latest.status not in ('recorded', 'aborted'):
        return None
    return latest.attempt_no + 1
