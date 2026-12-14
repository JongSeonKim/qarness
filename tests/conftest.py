import pytest

# CI는 마커로 작업을 나눠 돌린다. 마커가 없는 시험은 어느 작업에서도 돌지 않으므로 수집 단계에서 막는다.
_SUITES = frozenset({'unit', 'integration', 'api', 'contract', 'isolation'})


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """묶음 마커가 없는 시험이 있으면 수집을 멈춘다."""
    unmarked = [item.nodeid for item in items if not _SUITES & {mark.name for mark in item.iter_markers()}]
    if unmarked:
        raise pytest.UsageError(f'시험에 묶음 마커({", ".join(sorted(_SUITES))})가 없습니다: {", ".join(unmarked)}')
