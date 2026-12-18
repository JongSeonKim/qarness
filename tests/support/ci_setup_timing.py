"""Record pytest setup phases in the current GitHub Actions step summary."""

import os
import time

from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator


def _write(summary: Path, message: str) -> None:
    with suppress(OSError):
        print(message)
    try:
        with summary.open('a', encoding='utf-8') as output:
            print(message, file=output)
    except OSError, ValueError:
        with suppress(OSError):
            print('::warning title=CI timing telemetry unavailable::Could not write pytest setup timing.')


@contextmanager
def setup_phase(name: str) -> Generator[None]:
    """Record entry and completion without handling the operation's exception."""
    target = os.environ.get('GITHUB_STEP_SUMMARY')
    if not target:
        yield
        return

    summary = Path(target)
    start = time.monotonic()
    _write(summary, f'\n- {name} started at {datetime.now(UTC).isoformat(timespec="milliseconds")}')
    completed = False
    try:
        yield
        completed = True
    finally:
        status = 'completed' if completed else 'failed'
        at = datetime.now(UTC).isoformat(timespec='milliseconds')
        _write(summary, f'\n- {name} {status} at {at} ({time.monotonic() - start:.2f}s)')
