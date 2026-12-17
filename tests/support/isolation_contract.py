from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

CASES = yaml.safe_load(
    (Path(__file__).parents[1] / 'fixtures' / 'contracts' / 'e05_isolation.yaml').read_text(encoding='utf-8')
)
EPOCH = datetime(2026, 12, 16, tzinfo=UTC)


def minute(seconds: int) -> datetime:
    """Set an exact UTC timestamp relative to the contract's test minute."""
    return EPOCH + timedelta(seconds=seconds)
