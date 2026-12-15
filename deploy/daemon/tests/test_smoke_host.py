import json
import os
import subprocess

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Mapping

REGISTRY = Path(__file__).resolve().parents[1] / 'smoke/registry.sh'
RUN = REGISTRY.with_name('run.sh')
pytestmark = pytest.mark.unit


@pytest.fixture
def smoke_env() -> dict[str, str]:
    """Keep simulated smoke output out of the CI job summary."""
    env = os.environ.copy()
    env.pop('GITHUB_STEP_SUMMARY', None)
    return env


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


@pytest.mark.parametrize(
    ['failure', 'error', 'uploaded'],
    [
        ('', '', True),
        ('after-cutover', 'post-cutover rules changed', False),
        ('cutover-reject', 'could not verify zero non-registry packets after name cutover', False),
        ('before-upload', 'pre-upload rules changed', False),
        ('preflight-reject', 'could not verify zero non-registry packets before upload', False),
        ('cgroup', 'could not move registry client into its cgroup', False),
        ('final-read', 'could not read ip6tables', True),
        ('final-reject', 'iptables non-registry traffic rejected: 1 packets.', True),
    ],
)
def test_registry_smoke_gates_upload_and_success_on_isolation(
    tmp_path: Path, smoke_env: dict[str, str], failure: str, error: str, *, uploaded: bool
) -> None:
    """Require clean counters before upload and again before reporting success."""
    hosts = tmp_path / 'hosts'
    hosts.write_text('127.0.0.1 localhost\n')
    result = subprocess.run(
        [
            'bash',
            '-ec',
            """
source "$1"
source "$2"
scratch=$3
hosts=$4
failure=$5
registry_ip=172.31.0.2
engine_trust="$scratch/trust"
chain=QARNESS_TEST
publisher=smoke-tls
rev=test-revision
platform=linux/arm64
APPROVED_MANIFEST_SHA256=test-manifest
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
assert_egress_hooks() {
    local check_pid
    check_pid=$(exec sh -c 'printf "%s\\n" "$PPID"')
    [[ "$check_pid" == "$admin_pid" ]] || fail 'firewall check must run in the parent'
    if [[ -e "$scratch/uploaded" ]]; then
        touch "$scratch/post-upload-check"
    elif [[ -e "$scratch/preflight" ]]; then
        [[ "$failure" != before-upload ]] || fail 'pre-upload rules changed'
        touch "$scratch/pre-upload-check"
    else
        [[ "$failure" != after-cutover ]] || fail 'post-cutover rules changed'
        touch "$scratch/post-cutover-check"
    fi
}
assert_registry_tls() {
    local probe_pid
    probe_pid=$(exec sh -c 'printf "%s\\n" "$PPID"')
    [[ $(process_cgroup "$probe_pid") == "/$client_group" ]] || fail 'TLS preflight was outside the filter'
    [[ -e "$scratch/post-cutover-counters" ]] || fail 'TLS preflight ran before the post-cutover counters'
}
assert_registry_clients() {
    [[ -e "$scratch/engine-ready" ]] || fail 'manifest probe ran before the resolver cache expired'
    touch "$scratch/preflight"
}
uv() {
    local upload_pid upload_parent
    if [[ "$*" == *' build '* && "${!#}" == --push ]]; then
        upload_pid=$(exec sh -c 'printf "%s\\n" "$PPID"')
        upload_parent=$(ps -o ppid= -p "$upload_pid" | tr -d ' ')
        [[ $(process_cgroup "$upload_parent") == "/$client_group" ]] || fail 'upload was outside the filter'
        [[ -e "$scratch/pre-upload-check" ]] || fail 'upload ran before the pre-upload check'
        touch "$scratch/uploaded"
        printf 'test-tag\\n'
    else
        [[ "$*" == *' digests '* ]]
    fi
}
make_release() { :; }
external_verify() { :; }
prepare_install() { :; }
counterexamples() { :; }
install_release() { :; }
registry_summary() { :; }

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
            if [[ "$failure" == cgroup && -e "$scratch/preflight" ]]; then return 1; fi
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
            if [[ -e "$scratch/uploaded" ]]; then
                [[ -e "$scratch/post-upload-check" ]] || fail 'counters were read before the final firewall check'
                if [[ "$failure" == final-read && "$1" == ip6tables ]]; then return 4; fi
                if [[ "$failure" == final-reject && "$1" == iptables ]]; then
                    printf '1 50 REJECT\\n'
                    return 0
                fi
            elif [[ -e "$scratch/preflight" ]]; then
                [[ -e "$scratch/pre-upload-check" ]] || fail 'counters were read before the pre-upload firewall check'
                if [[ "$failure" == preflight-reject && "$1" == iptables ]]; then
                    printf '1 50 REJECT\\n'
                    return 0
                fi
            else
                [[ -e "$scratch/post-cutover-check" ]] || fail 'counters ran before the post-cutover firewall check'
                if [[ "$failure" == cutover-reject && "$1" == iptables ]]; then
                    printf '1 50 REJECT\\n'
                    return 0
                fi
                [[ "$1" != ip6tables ]] || touch "$scratch/post-cutover-counters"
            fi
            if [[ -e "$scratch/rejected" ]]; then printf '1 50 REJECT\\n'
            else printf '0 0 REJECT\\n'; fi
            ;;
        *) return 1 ;;
    esac
}

run_isolated_registry_smoke "$hosts"
""",
            'test-smoke',
            str(RUN),
            str(REGISTRY),
            str(tmp_path),
            str(hosts),
            failure,
        ],
        env=smoke_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (tmp_path / 'uploaded').exists() == uploaded, result.stderr
    success = 'External registry requests: 0. Real GHCR writes: 0.'
    if failure:
        assert result.returncode == 1
        assert success not in result.stdout
        assert error in result.stderr + result.stdout
        return

    assert result.returncode == 0, result.stderr
    assert result.stderr.splitlines() == ['lookup']
    assert '172.31.0.2 ghcr.io' in hosts.read_text()
    assert (tmp_path / 'hosts.original').read_text() == '127.0.0.1 localhost\n'
    assert success in result.stdout


@pytest.mark.parametrize(
    ['listing', 'exit_code', 'error'],
    [
        ('0 0 REJECT', 0, ''),
        ('0 0 REJECT', 4, 'could not read ip6tables'),
        ('0 0 LOG', 0, 'missing or invalid ip6tables'),
        ('2 100 REJECT', 0, ''),
    ],
)
def test_egress_counts_requires_successful_reject_counter_read(
    smoke_env: dict[str, str], listing: str, exit_code: int, error: str
) -> None:
    """Distinguish zero rejects from a failed read, a missing row, and nonzero counts."""
    result = subprocess.run(
        [
            'bash',
            '-ec',
            """
source "$1"
source "$2"
chain=QARNESS_TEST
sudo() {
    if [[ "$1" == iptables ]]; then
        printf '0 0 REJECT\\n'
    else
        printf '%s\\n' "$listing"
        return "$exit_code"
    fi
}
listing=$3
exit_code=$4
egress_counts || exit 23
""",
            'test-smoke',
            str(RUN),
            str(REGISTRY),
            listing,
            str(exit_code),
        ],
        env=smoke_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (0 if (listing, exit_code) == ('0 0 REJECT', 0) else 23)
    if error:
        assert error in result.stderr
        assert 'ip6tables non-registry traffic rejected:' not in result.stdout
    else:
        assert f'ip6tables non-registry traffic rejected: {listing.split()[0]} packets.' in result.stdout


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
