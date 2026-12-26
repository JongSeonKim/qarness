import operator

from typing import Any

import pytest

from backend.app.daemon.domain.control import choose_updates
from backend.common.daemon_contract import TERMINATION_UPDATES_PER_RECONCILE
from tests.support.contract_tables import ACTIONS, DAEMON_CONTROL


@pytest.mark.parametrize(('sent', 'expected'), ACTIONS['update_repeats'])
def test_repeated_termination_updates_keep_the_first(sent: list[list[Any]], expected: list[list[Any]]) -> None:
    chosen = choose_updates(
        [tuple(item) for item in sent],
        identity=operator.itemgetter(0),
        limit=TERMINATION_UPDATES_PER_RECONCILE,
    )

    assert [list(item) for item in chosen] == expected


@pytest.mark.parametrize(('distinct', 'repeats', 'expected'), ACTIONS['update_limits'])
def test_update_limits_count_distinct_assignments_after_repeats(distinct: int, repeats: int, expected: int) -> None:
    first = ('n0', 1)
    sent = [first] * repeats + [(f'n{index}', 1) for index in range(distinct)]
    chosen = choose_updates(
        sent,
        identity=operator.itemgetter(0),
        limit=TERMINATION_UPDATES_PER_RECONCILE,
    )

    assert [name for name, _ in chosen] == [f'n{index}' for index in range(expected)]


def test_the_update_limit_matches_the_contract() -> None:
    assert DAEMON_CONTROL['x-qarness-values']['termination_updates_per_reconcile'] == TERMINATION_UPDATES_PER_RECONCILE
