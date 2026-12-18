"""Partition the live pytest collection and report completed tests to CI."""

import base64
import json
import os
import zlib

from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from subprocess import Popen
from sys import float_info
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

    from xdist.workermanage import WorkerController


def partition(nodeids: list[str], timings: dict[str, float], count: int) -> dict[str, int]:
    """Place each test on the lightest shard, using a stable tie-breaker."""
    known = [timings[nodeid] for nodeid in nodeids if nodeid in timings]
    fallback = median(known) if known else 1.0
    weights = {nodeid: timings.get(nodeid, fallback) for nodeid in nodeids}
    totals = [0.0] * count
    result = {}
    for nodeid in sorted(nodeids, key=lambda nodeid: (-weights[nodeid], nodeid)):
        shard = min(range(count), key=totals.__getitem__)
        totals[shard] += weights[nodeid]
        result[nodeid] = shard
    return result


def _timings(snapshot: str) -> dict[str, float]:
    if not snapshot:
        return {}
    try:
        data = json.loads(zlib.decompress(base64.b64decode(snapshot, validate=True)))
    except ValueError, zlib.error:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        nodeid: seconds
        for nodeid, seconds in data.items()
        if type(seconds) in (int, float) and 0 < seconds <= float_info.max
    }


class ControllerShard:
    def __init__(self, index: int, count: int, timings: dict[str, float], report: Path) -> None:
        self.index = index
        self.count = count
        self.timings = timings
        self.report = report
        self.collection: list[str] | None = None
        self.calls: Counter[str] = Counter()
        self.durations: dict[str, float] = defaultdict(float)
        self.failed = False
        self.exit_directory: Path | None = None
        self.worker_exits: dict[Path, Popen[bytes] | None] = {}

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        nodeids = [item.nodeid for item in items]
        self.collection = sorted(nodeids)
        if len(set(nodeids)) != len(nodeids):
            raise pytest.UsageError('Controller test collection contains duplicate node IDs')
        assigned = partition(nodeids, self.timings, self.count)
        deselected = [item for item in items if assigned[item.nodeid] != self.index]
        config.hook.pytest_deselected(items=deselected)
        items[:] = [item for item in items if assigned[item.nodeid] == self.index]

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        self.failed |= report.skipped

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.failed |= not report.passed
        self.durations[report.nodeid] += report.duration
        if report.when == 'call':
            self.calls[report.nodeid] += 1

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node: WorkerController) -> None:
        assert self.exit_directory is not None
        exit_file = self.exit_directory / str(node.workerinput['workerid'])
        # execnet 2.1 exposes the local child only on its private gateway transport.
        process = getattr(getattr(node.gateway, '_io', None), 'popen', None)
        self.worker_exits[exit_file] = process if isinstance(process, Popen) else None
        node.workerinput['controller_shard_exit_file'] = str(exit_file)

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: WorkerController, error: object) -> None:
        output = getattr(node, 'workeroutput', {})
        data = output.get('controller_shard')
        if error or output.get('exitstatus') != pytest.ExitCode.OK or not data or data['collection'] is None:
            self.failed = True
            return
        self.failed |= data['failed'] or (self.collection is not None and self.collection != data['collection'])
        self.collection = data['collection']

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if hasattr(session.config, 'workeroutput'):
            session.config.workeroutput['controller_shard'] = {
                'collection': self.collection,
                'failed': self.failed or exitstatus != pytest.ExitCode.OK or session.exitstatus != pytest.ExitCode.OK,
            }

    def _workers_exited_cleanly(self) -> bool:
        try:
            return all(
                process is not None and process.poll() == 0 and file.read_bytes() == b'0'
                for file, process in self.worker_exits.items()
            )
        except OSError:
            return False

    def finish(self, exitstatus: int) -> int:
        """Write the successful shard report after xdist has torn down its workers."""
        if exitstatus != pytest.ExitCode.OK:
            return exitstatus
        if (
            self.failed
            or not self._workers_exited_cleanly()
            or self.collection is None
            or set(self.calls.values()) != {1}
        ):
            print('Controller shard has a skip, failed worker, or incomplete or duplicate test executions.')
            return pytest.ExitCode.TESTS_FAILED
        self.report.parent.mkdir(parents=True, exist_ok=True)
        self.report.write_text(
            json.dumps({
                'collected': self.collection,
                'completed': {nodeid: round(self.durations[nodeid], 6) for nodeid in self.calls},
            }),
            encoding='utf-8',
        )
        return exitstatus


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_cmdline_main(config: pytest.Config) -> Generator[None, int, int]:
    """Observe pytest's return code after session-finish hooks and teardown."""
    count = int(os.environ['CI_SHARD_COUNT'])
    index = int(os.environ['CI_SHARD_INDEX'])
    if count < 2 or not 0 <= index < count:
        raise pytest.UsageError('Invalid controller shard count or index')
    shard = ControllerShard(
        index, count, _timings(os.environ.get('CI_SHARD_TIMINGS', '')), Path(os.environ['CI_SHARD_REPORT'])
    )
    config.pluginmanager.register(shard)

    if hasattr(config, 'workerinput'):
        exitstatus = yield
        # xdist can send workerfinished before an outer session-finish hook changes the status.
        exit_file = Path(config.workerinput['controller_shard_exit_file'])
        pending = exit_file.with_suffix('.tmp')
        pending.write_text(str(int(exitstatus)), encoding='ascii')
        pending.replace(exit_file)
        return exitstatus

    with TemporaryDirectory(prefix='pytest-shard-exits-') as directory:
        shard.exit_directory = Path(directory)
        exitstatus = yield
        return shard.finish(exitstatus)
