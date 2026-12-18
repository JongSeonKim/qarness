"""Report the elapsed steps of each CI job against its warning budget."""

import os
import time

from pathlib import Path

BUDGETS = {
    'paths': 12,
    'boundaries': 40,
    'secrets': 35,
    'controller-checks': 75,
    'controller-tests': 90,
    'controller-image': 55,
    'author-mcp-wheel': 90,
    'result': 15,
}


def main() -> None:
    job = os.environ['GITHUB_JOB']
    budget = BUDGETS[job]
    elapsed = (time.monotonic_ns() - int(os.environ['CI_JOB_STARTED_NS'])) / 1_000_000_000
    detail = f'{job} took {elapsed:.1f}s (budget {budget}s).'
    if elapsed > budget:
        print(f'::warning title=CI time budget exceeded::{detail}')
    else:
        print(detail)

    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as summary:
        print(f'### CI job time\n\n{detail}', file=summary)


if __name__ == '__main__':
    main()
