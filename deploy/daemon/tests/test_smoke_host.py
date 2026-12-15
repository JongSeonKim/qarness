import os
import subprocess

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Mapping

REGISTRY = Path(__file__).resolve().parents[1] / 'smoke/registry.sh'
pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ['env', 'marker', 'expected'],
    [
        ({}, '', 'GitHub-hosted'),
        (
            {
                'GITHUB_ACTIONS': 'true',
                'RUNNER_ENVIRONMENT': 'self-hosted',
                'RUNNER_OS': 'Linux',
                'ImageOS': 'ubuntu24',
            },
            '',
            'GitHub-hosted',
        ),
        (
            {
                'GITHUB_ACTIONS': 'true',
                'RUNNER_ENVIRONMENT': 'github-hosted',
                'RUNNER_OS': 'Linux',
                'ImageOS': 'ubuntu24',
            },
            '.dockerenv',
            'runner VM itself',
        ),
    ],
)
def test_disposable_host_gate_rejects_unsupported_hosts(
    tmp_path: Path, env: Mapping[str, str], marker: str, expected: str
) -> None:
    """Exercise the read-only host gate with Linux and simulated runner markers."""
    if marker:
        (tmp_path / marker).touch()
    result = subprocess.run(
        [
            'bash',
            '-ec',
            """
uname() { printf '%s\\n' Linux; }
fail() { printf '%s\\n' "$*" >&2; exit 1; }
source "$1"
assert_disposable_host "$2"
""",
            'test-smoke',
            str(REGISTRY),
            str(tmp_path),
        ],
        env={'PATH': os.environ['PATH'], **env},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert expected in result.stderr


def test_egress_jumps_are_scoped_to_registry_clients_and_docker_bridges(tmp_path: Path) -> None:
    """Confirm that both IP families filter only the smoke and Engine clients and the Docker bridges."""
    result = subprocess.run(
        [
            'bash',
            '-ec',
            """
source "$1"
sudo() { printf '%s\\n' "$*"; }
scratch=$2
chain=QARNESS_TEST
network=123456789012abcd
output_groups=(qarness-smoke system.slice/docker.service system.slice/containerd.service)
for fw in iptables ip6tables; do egress_jumps "$fw" add; done
""",
            'test-smoke',
            str(REGISTRY),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    expected = {
        f'{fw} -w -I {hook} 1 {selector} -j QARNESS_TEST'
        for fw in ('iptables', 'ip6tables')
        for hook, selector in (
            ('OUTPUT', '-m cgroup --path qarness-smoke'),
            ('OUTPUT', '-m cgroup --path system.slice/docker.service'),
            ('OUTPUT', '-m cgroup --path system.slice/containerd.service'),
            ('FORWARD', '-i br-123456789012'),
            ('FORWARD', '-i docker0'),
        )
    }
    assert set(result.stdout.splitlines()) == expected
