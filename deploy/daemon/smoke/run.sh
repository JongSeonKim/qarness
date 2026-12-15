#!/usr/bin/env bash

fail() { printf 'smoke: %s\n' "$*" >&2; exit 1; }
report() {
    printf '%s\n' "$*"
    if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then printf '%s\n' "$*" >> "$GITHUB_STEP_SUMMARY"; fi
}

verify_registry_clients() {
    assert_registry_address
    assert_registry_tls
    assert_registry_clients
}

run_registry_smoke() {
    export BUILDX_BUILDER=$publisher
    tag=$(uv run --locked --offline python deploy/daemon/images.py build --channel test --revision "$rev" \
        --layouts "$scratch/oci" --push)
    uv run --locked --offline python deploy/daemon/images.py digests --channel test --tag "$tag" > "$scratch/digests.json"
    make_release
    external_verify "$scratch/good" "$APPROVED_MANIFEST_SHA256"
    prepare_install
    report "| Counterexample ($platform) | Stopped at |"
    report '| --- | --- |'
    counterexamples
    install_release
    registry_summary
}

run_isolated_registry_smoke() {
    cutover_registry "$1"
    assert_egress_hooks
    report 'Egress counters after registry name cutover'
    egress_counts || fail 'could not verify zero non-registry packets after name cutover'
    in_registry_client_scope verify_registry_clients

    # Verify host rules and counters in the parent before launching the uploader.
    assert_egress_hooks
    report 'Egress counters before registry upload'
    egress_counts || fail 'could not verify zero non-registry packets before upload'
    daemon_owned=1
    in_registry_client_scope run_registry_smoke

    assert_egress_hooks
    report 'Egress counters after registry smoke'
    egress_counts || fail 'could not verify zero non-registry packets'
    report 'External registry requests: 0. Real GHCR writes: 0. The TLS registry logged all three test uploads on the private bridge.'
}

if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return; fi

set -euo pipefail
umask 077

repo=$(cd -- "$(dirname -- "$0")/../../.." && pwd)
cd "$repo"
# shellcheck source=deploy/daemon/smoke/registry.sh
source deploy/daemon/smoke/registry.sh
# shellcheck source=deploy/daemon/smoke/install.sh
source deploy/daemon/smoke/install.sh
# shellcheck source=deploy/daemon/smoke/socket.sh
source deploy/daemon/smoke/socket.sh

mode=${1:-}
case "$mode" in
    --disposable-linux)
        assert_disposable_host /
        platform=${2:?select linux/amd64 or linux/arm64}
        case "$platform" in linux/amd64|linux/arm64) ;; *) fail "unsupported platform $platform" ;; esac
        ;;
    --check-disposable-host) assert_disposable_host /; exit ;;
    --prepare-only|--trust-only) ;;
    *) fail 'usage: run.sh --disposable-linux {linux/amd64|linux/arm64} | --prepare-only | --trust-only | --check-disposable-host' ;;
esac
assert_default_hostname
daemon_start=${QARNESS_SMOKE_DAEMON_START:-1}
case "$daemon_start" in 0|1) ;; *) fail 'QARNESS_SMOKE_DAEMON_START must be 0 or 1' ;; esac

scratch=$(mktemp -d /tmp/qarness-smoke.XXXXXXXX)
suffix=$(printf '%s' "${scratch##*.}" | tr '[:upper:]' '[:lower:]')
name="qarness-smoke-$suffix"
prepare_builder="$name-prep"
prepare_network=
publisher="$name-tls"
engine_trust=/etc/docker/certs.d/ghcr.io
chain="QARNESS_${scratch##*.}"
network=
registry=
daemon_owned=0
output_groups=()

cleanup() {
    local rc=$? cleanup_failed=0 volume
    trap - EXIT
    trap '' INT TERM
    set +e
    if [[ "$mode" != --trust-only ]]; then
        if [[ "$daemon_owned" == 1 ]] && docker container inspect qarness-daemon >/dev/null 2>&1; then
            docker rm --force --volumes qarness-daemon >/dev/null || cleanup_failed=1
        fi
        if [[ "$mode" == --disposable-linux ]]; then
            for volume in "${name}_"{token,journal,evidence}; do
                if docker volume inspect "$volume" >/dev/null 2>&1; then
                    docker volume rm "$volume" >/dev/null || cleanup_failed=1
                fi
            done
        fi
        local builder
        for builder in "$publisher" "$prepare_builder"; do
            if docker buildx inspect "$builder" >/dev/null 2>&1; then
                docker buildx rm "$builder" >/dev/null || cleanup_failed=1
            fi
        done
        if [[ -n "$registry" ]]; then
            docker rm --force --volumes "$registry" >/dev/null || cleanup_failed=1
        fi
        if [[ -n "$network" ]]; then docker network rm "$network" >/dev/null || cleanup_failed=1; fi
        if [[ -n "$prepare_network" ]]; then
            docker network rm "$prepare_network" >/dev/null || cleanup_failed=1
        fi
        if [[ -f "$scratch/trust.created" ]]; then
            sudo rm -f "$engine_trust/ca.crt" && sudo rmdir "$engine_trust" || cleanup_failed=1
        fi
        if [[ "$rc" != 0 && -f "$scratch/iptables.created" && -f "$scratch/ip6tables.created" ]]; then
            egress_counts
            report_rejected_egress
        fi
        if [[ -f "$scratch/iptables.created" || -f "$scratch/ip6tables.created" ]]; then
            unblock_egress || cleanup_failed=1
        fi
        if [[ -f "$scratch/cgroup.created" ]]; then
            sudo -n rmdir "/sys/fs/cgroup/$client_group" || cleanup_failed=1
        fi
        if [[ -f "$scratch/hosts.changed" ]]; then
            # shellcheck disable=SC2024
            sudo tee /etc/hosts < "$scratch/hosts.original" >/dev/null || cleanup_failed=1
        fi
    fi
    rm -rf "$scratch" || cleanup_failed=1
    if [[ "$cleanup_failed" == 1 ]]; then
        printf 'smoke: cleanup failed\n' >&2
        if [[ "$rc" == 0 ]]; then rc=1; fi
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ "$mode" == --disposable-linux ]]; then
    export OPENSSL=${OPENSSL:-openssl}
    [[ $("$OPENSSL" version) == 'OpenSSL 3.'* ]] || fail 'OpenSSL 3 is required for registry TLS'
    contract_sha256=${QARNESS_CONTRACT_SHA256:-}
else
    contract_sha256=$(uv run --locked --offline python -m protocol.contracts.tooling.bundle verify)
fi
[[ "$contract_sha256" =~ ^[0-9a-f]{64}$ && "$contract_sha256" != "$(printf '%064d' 0)" ]] ||
    fail 'expected a nonzero SHA-256 from the verified contract candidate'
rev=${GITHUB_SHA:-$(git rev-parse HEAD)}
if [[ "$mode" == --trust-only ]]; then
    platform=linux/arm64
    tag=local
    jq -n --arg p "$platform" --arg repo "$registry_repo" '
        {($p): {daemon: 1, tc: 2, review: 3} | with_entries(
            .value = {release: ($repo + "/" + .key + "@sha256:" + ("0" * 63) + (.value|tostring))}
        )}
    ' > "$scratch/digests.json"
    make_release
    external_verify "$scratch/good" "$APPROVED_MANIFEST_SHA256"
    check_target "$scratch/good"
    report '| Counterexample | Stopped at |'
    report '| --- | --- |'
    approval_counterexamples
    prepare_install
    INSTALL_ACTION=update install_preflight "$scratch/good"
    report 'E01 independent approval and install/update preflight passed.'
    exit
fi

endpoint=${DOCKER_HOST:-}
if [[ -n "${DOCKER_CONTEXT:-}" || -z "$endpoint" ]]; then
    endpoint=$(docker context inspect "$(docker context show)" --format '{{(index .Endpoints "docker").Host}}')
fi
[[ "$endpoint" == unix:///* ]] || fail 'a local Unix Docker endpoint is required'
# All registry clients start without saved auth, proxy settings, mirrors, or ambient CA overrides.
unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH BUILDX_BUILDER BUILDX_CONFIG
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY http_proxy https_proxy all_proxy no_proxy
unset SSL_CERT_FILE SSL_CERT_DIR
client_plugins="${DOCKER_CONFIG:-$HOME/.docker}/cli-plugins"
export DOCKER_HOST=$endpoint DOCKER_CONFIG="$scratch/docker"
mkdir "$DOCKER_CONFIG"
if ! docker buildx version >/dev/null 2>&1 && [[ -x "$client_plugins/docker-buildx" ]]; then
    mkdir "$DOCKER_CONFIG/cli-plugins"
    ln -s "$client_plugins/docker-buildx" "$DOCKER_CONFIG/cli-plugins/docker-buildx"
fi
docker buildx version
printf '{"auths":{}}\n' > "$DOCKER_CONFIG/config.json"
export BUILDX_BUILDER=$prepare_builder

if [[ "$mode" == --disposable-linux ]]; then
    [[ "$endpoint" == unix:///var/run/docker.sock ]] || fail 'use the disposable host Engine'
    sudo -n true
    assert_dns_isolation
    if docker container inspect qarness-daemon >/dev/null 2>&1; then
        fail 'the disposable Engine must start without qarness-daemon'
    fi
    docker info --format '{{json .}}' | jq -e '
        all(.HttpProxy, .HttpsProxy; . == null or . == "") and
        (.RegistryConfig.Mirrors | length == 0) and
        (.RegistryConfig.IndexConfigs["ghcr.io"].Secure != false) and
        all(.RegistryConfig.InsecureRegistryCIDRs[]; . == "127.0.0.0/8" or . == "::1/128")
    ' >/dev/null
    docker pull "$registry_image"
    docker pull "$buildkit_image"
    if [[ $(docker version --format '{{.Server.Arch}}') == amd64 ]]; then
        docker pull "$binfmt_image"
        docker run --rm --pull never --network none --privileged "$binfmt_image" --install arm64
        grep -q '^flags:.*F' /proc/sys/fs/binfmt_misc/qemu-aarch64
    fi
else
    # This path does not install binfmt or add images to the local Engine.
    docker image inspect "$buildkit_image" >/dev/null || fail 'the pinned BuildKit image must already exist locally'
fi

# Keep preparation on a separate bridge, and reserve its subnet until cleanup.
# Late replies to the removed builder must not land on a daemon reusing its address.
prepare_network=$(docker network create --driver bridge "$prepare_builder")
docker buildx create --name "$prepare_builder" --driver docker-container \
    --driver-opt "image=$buildkit_image" --driver-opt "network=$prepare_network" >/dev/null
docker buildx inspect --bootstrap "$prepare_builder" >/dev/null
assert_container_network "buildx_buildkit_${prepare_builder}0" "$prepare_builder" "$prepare_network"
uv run --locked --offline python deploy/daemon/images.py prepare --layouts "$scratch/oci" --revision "$rev"
docker buildx rm "$prepare_builder"
[[ $(docker network inspect "$prepare_network" --format '{{len .Containers}}') == 0 ]] ||
    fail 'the preparation bridge must be empty before registry cutover'
if [[ "$mode" == --prepare-only ]]; then
    # Exercise the same OCI input, platform selection and build frontend as the publisher.
    docker buildx create --name "$publisher" --driver docker-container --driver-opt "image=$buildkit_image" \
        --driver-opt network=none >/dev/null
    docker buildx inspect --bootstrap "$publisher" >/dev/null
    assert_container_network "buildx_buildkit_${publisher}0" none
    BUILDX_BUILDER=$publisher uv run --locked --offline python deploy/daemon/images.py build \
        --channel test --revision "$rev" --layouts "$scratch/oci"
    report 'Prepared and reassembled the three multi-platform images with a networkless builder.'
    exit
fi

issue_certificates
registry_up
assert_host_route
unset BUILDX_BUILDER
publisher_up
run_isolated_registry_smoke /etc/hosts
