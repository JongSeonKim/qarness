import json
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


def test_registry_cutover_resolves_name_only_after_mapping_and_checks_rejects(tmp_path: Path) -> None:
    """Keep the admin shell outside the filter and age the daemon hosts cache before registry requests."""
    hosts = tmp_path / 'hosts'
    hosts.write_text('127.0.0.1 localhost\n')
    result = subprocess.run(
        [
            'bash',
            '-ec',
            """
source "$1"
scratch=$2
hosts=$3
registry_ip=172.31.0.2
engine_trust="$scratch/trust"
chain=QARNESS_TEST
report() { printf '%s\\n' "$*"; }
fail() { printf '%s\\n' "$*" >&2; exit 1; }
admin_pid=$$
prepare_client_scope() { client_group=smoke-clients; registry_pids=(123 456); report 'cgroup'; }
block_egress() {
    ! grep -q 'ghcr.io' "$hosts" || fail 'registry name switched before egress was blocked'
    touch "$scratch/blocked"
    report 'filter'
}
process_cgroup() {
    if [[ -f "$scratch/scoped-pid" && "$1" == "$(cat "$scratch/scoped-pid")" ]]; then
        printf '/%s\\n' "$client_group"
    else
        printf '/runner\\n'
    fi
}
sleep() {
    [[ "$1" -ge 5 && -e "$scratch/engine-hosts-456" ]] || fail 'hosts cache wait started before engine mapping check'
    touch "$scratch/engine-ready"
}
registry_probe() {
    probe_pid=$(exec sh -c 'printf "%s\\n" "$PPID"')
    [[ $(process_cgroup "$probe_pid") == "/$client_group" ]] || fail 'registry probe was left outside the filter'
    assert_registry_address
    if [[ ! -e "$scratch/engine-ready" ]]; then
        touch "$scratch/rejected"
        printf '%s\\n' 'lookup ghcr.io: operation not permitted' >&2
    fi
}
getent() {
    if grep -q 'ghcr.io' "$hosts"; then
        report 'lookup' >&2
        printf '%s STREAM ghcr.io\\n' "$registry_ip"
    else
        if [[ -e "$scratch/blocked" ]]; then touch "$scratch/rejected"; fi
        return 2
    fi
}
sudo() {
    case "$1" in
        test|mkdir|install) return 0 ;;
        -n)
            [[ "$2" == tee && "$3" == "/sys/fs/cgroup/$client_group/cgroup.procs" ]] || return 1
            cat > "$scratch/scoped-pid"
            [[ "$(cat "$scratch/scoped-pid")" != "$admin_pid" ]] || fail 'admin shell was placed inside the filter'
            ;;
        tee)
            [[ "$2" == -a && "$3" == "$hosts" && -e "$scratch/blocked" ]] || return 1
            command tee -a "$hosts"
            ;;
        cmp)
            if [[ "$3" == "$engine_trust/ca.crt" && "$4" == "$scratch/ca.crt" ]]; then return 0; fi
            [[ "$2" == -s && "$3" == "$hosts" ]] || return 1
            grep -Fxq "$registry_ip ghcr.io" "$hosts" || return 1
            case "$4" in
                /proc/123/root/etc/hosts) touch "$scratch/engine-hosts-123" ;;
                /proc/456/root/etc/hosts)
                    [[ -e "$scratch/engine-hosts-123" ]] && touch "$scratch/engine-hosts-456"
                    ;;
                *) return 1 ;;
            esac
            ;;
        iptables|ip6tables)
            if [[ -e "$scratch/rejected" ]]; then printf '1 50 REJECT\\n'; fi
            ;;
        *) return 1 ;;
    esac
}

cutover_registry "$hosts"
in_registry_client_scope registry_probe
[[ $(process_cgroup "$admin_pid") == /runner ]] || fail 'admin shell cannot read scoped counters without DNS'
egress_counts || fail 'lookup leaked outside the trial registry'
touch "$scratch/rejected"
if egress_counts; then fail 'rejected packets were ignored'; fi
""",
            'test-smoke',
            str(REGISTRY),
            str(tmp_path),
            str(hosts),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr.splitlines() == ['lookup']
    assert '172.31.0.2 ghcr.io' in hosts.read_text()
    assert (tmp_path / 'hosts.original').read_text() == '127.0.0.1 localhost\n'
    assert result.stdout.splitlines() == [
        'cgroup',
        'filter',
        'iptables non-registry traffic rejected: 0 packets.',
        'ip6tables non-registry traffic rejected: 0 packets.',
        'iptables non-registry traffic rejected: 1 packets.',
        'ip6tables non-registry traffic rejected: 1 packets.',
    ]


@pytest.mark.parametrize(
    ['network_mode', 'networks', 'network_id', 'expected_success'],
    [
        ('isolation-id', {'trial': {'NetworkID': 'isolation-id'}}, 'isolation-id', True),
        ('trial', {'trial': {'NetworkID': 'isolation-id'}}, 'isolation-id', True),
        ('host', {'trial': {'NetworkID': 'isolation-id'}}, 'isolation-id', False),
        ('trial', {'trial': {'NetworkID': 'other-bridge'}}, 'isolation-id', False),
        ('trial', {'trial': {'NetworkID': 'isolation-id'}, 'bridge': {}}, 'isolation-id', False),
    ],
)
def test_container_network_requires_the_expected_mode_and_attachment(
    network_mode: str, networks: dict[str, dict[str, str]], network_id: str, *, expected_success: bool
) -> None:
    """Reject host mode, mismatched bridge IDs and any unexpected extra network."""
    result = subprocess.run(
        [
            'bash',
            '-ec',
            """
source "$1"
docker() { printf '%s\\n' "$inspect"; }
fail() { printf '%s\\n' "$*" >&2; exit 1; }
inspect=$2
assert_container_network smoke trial "$3"
""",
            'test-smoke',
            str(REGISTRY),
            json.dumps({'HostConfig': {'NetworkMode': network_mode}, 'NetworkSettings': {'Networks': networks}}),
            network_id,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == int(not expected_success), result.stderr
