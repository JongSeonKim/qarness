#!/usr/bin/env bash
set -euo pipefail

make_release() {
    export APPROVED_CHANNEL=test APPROVED_PROTOCOL=1.0.0
    export APPROVED_CONTRACT_SHA256="$contract_sha256" APPROVED_PLATFORM="$platform"
    mkdir "$scratch/good"
    jq -e --arg platform "$platform" --arg version "${tag#v}" --arg contract "$contract_sha256" '
        {
            protocol: "1.0.0", contract_sha256: $contract, runner_release: $version,
            channel: "test", worker_protocol: "1.0.0", linux_platform: $platform,
            images: (.[$platform] | map_values(.release)),
            cli: {codex: "test", claude: "test"},
            models: {codex: ["test"], claude: ["test"]},
            install_url: "https://example.invalid/qarness-runner"
        }
    ' "$scratch/digests.json" > "$scratch/good/input.json"
    canonicalize_release "$scratch/good/input.json" "$scratch/good/release.json"
    export PIN_FILE="$scratch/owner-approved.sha256" APPROVED_MANIFEST_SHA256
    APPROVED_MANIFEST_SHA256=$(manifest_hash "$scratch/good")
    printf '%s\n' "$APPROVED_MANIFEST_SHA256" > "$PIN_FILE"
    chmod 0444 "$PIN_FILE"
}

canonicalize_release() {
    uv run --locked --offline python - "$1" "$2" <<'PYTHON'
import sys
from pathlib import Path
from qarness_protocol.canonical import canonical_bytes, parse_json

source, target = map(Path, sys.argv[1:])
target.write_bytes(canonical_bytes(parse_json(source.read_bytes())))
PYTHON
}

manifest_hash() (
    cd "$1" || exit
    local hash_line
    if command -v sha256sum >/dev/null; then
        hash_line=$(sha256sum release.json) || exit
    else
        hash_line=$(shasum -a 256 release.json) || exit
    fi
    printf '%s\n' "${hash_line%% *}"
)

external_verify() (
    cd "$1" || exit
    PIN_FILE="${3:-$PIN_FILE}" S11_MANIFEST_SHA256="$2" sh "$repo/daemon/tests/e01/host_verify.sh"
)

path_pull() (
    cd "$1"
    sh "$repo/daemon/tests/e01/path_pull.sh"
)

# This is the selected install target in an emulated matrix entry. E01 additionally checks
# the OS and architecture of every pulled image against the approved platform.
check_target() {
    jq -e --arg target "$platform" --arg contract "$contract_sha256" '
        .linux_platform == $target and .protocol == "1.0.0" and .worker_protocol == "1.0.0" and
        .contract_sha256 == $contract
    ' "$1/release.json" >/dev/null
}

release_case() {
    local dir="$scratch/$1" filter=$2 ref=${3:-}
    mkdir "$dir"
    jq -e --arg tag "$tag" --arg index "${index_digest:-}" --arg missing "${missing_ref##*@}" --arg ref "$ref" \
        "$filter" "$scratch/good/release.json" > "$dir/input.json"
    canonicalize_release "$dir/input.json" "$dir/release.json"
}

reject_case() {
    local case_name=$1 expected=$2 approved=$3 actual
    local dir="$scratch/$case_name" log="$scratch/$case_name.log"
    if ! external_verify "$dir" "$approved" "${4:-$PIN_FILE}" > "$log" 2>&1; then
        actual='E01 external verify'
    elif ! check_target "$dir" >> "$log" 2>&1; then
        actual='Host target check'
    elif ! path_pull "$dir" >> "$log" 2>&1; then
        actual='E01 path/index/pull'
    else
        actual='accepted'
    fi
    if [[ "$actual" == accepted || "$actual" != "$expected" ]]; then
        cat "$log" >&2
        fail "$case_name: expected $expected, got $actual"
    fi
    report "| $case_name | $actual |"
}

approval_counterexamples() {
    local changed="$scratch/manifest-bytes-changed" offered_update
    cp -R "$scratch/good" "$changed"
    printf '\n' >> "$changed/release.json"
    reject_case manifest-bytes-changed 'E01 external verify' "$APPROVED_MANIFEST_SHA256"

    release_case unapproved-update '.runner_release = "candidate-update"'
    offered_update=$(manifest_hash "$scratch/unapproved-update")
    reject_case unapproved-update 'E01 external verify' "$offered_update"
    cp -R "$scratch/unapproved-update" "$scratch/s11-only"
    reject_case s11-only 'E01 external verify' "$offered_update" "$scratch/no-owner-pin"
}

counterexamples() {
    index_digest=$(docker buildx imagetools inspect "$registry_repo/daemon:$tag" --format '{{json .Manifest}}' | jq -er '.digest | ltrimstr("sha256:")')
    approval_counterexamples

    release_case platform-mismatch '.linux_platform |= if . == "linux/amd64" then "linux/arm64" else "linux/amd64" end'
    release_case channel-mismatch '.channel = "production"'
    release_case role-swap '.images.review |= sub("/review@"; "/tc@")'
    # shellcheck disable=SC2016
    release_case tag-instead-of-digest '.images.daemon |= (split("@")[0] + ":" + $tag)'
    # shellcheck disable=SC2016
    release_case index-instead-of-manifest '.images.daemon |= (split("@")[0] + "@sha256:" + $index)'
    # shellcheck disable=SC2016
    release_case missing-image '.images.daemon |= (split("@")[0] + "@" + $missing)'

    local case_name expected
    for case_name in platform-mismatch channel-mismatch role-swap tag-instead-of-digest \
        index-instead-of-manifest missing-image; do
        expected='E01 path/index/pull'
        if [[ "$case_name" == platform-mismatch ]]; then expected='E01 external verify'; fi
        local pin="$scratch/$case_name.sha256" approved
        approved=$(manifest_hash "$scratch/$case_name")
        printf '%s\n' "$approved" > "$pin"
        reject_case "$case_name" "$expected" "$approved" "$pin"
    done
}

ensure_images_absent() {
    local ref
    while read -r ref; do
        if docker image inspect "$ref" >/dev/null 2>&1; then docker image rm "$ref"; fi
        if docker image inspect "$ref" >/dev/null 2>&1; then fail "image still present: $ref"; fi
    done < <(jq -er --arg p "$platform" '.[$p][].release' "$scratch/digests.json")
}

wait_ready() {
    local attempt
    for ((attempt = 0; attempt < 30; attempt++)); do
        if docker logs qarness-daemon 2>&1 | jq -Rse --arg manifest "$APPROVED_MANIFEST_SHA256" '
             split("\n") | map(fromjson? | select(type == "object"))
             | any(.event == "ready" and .manifest_sha256 == $manifest)
        ' >/dev/null; then
            [[ $(docker inspect --format '{{.State.Running}} {{.RestartCount}}' qarness-daemon) == 'true 0' ]]
            return
        fi
        sleep 1
    done
    fail "daemon did not log a ready event"
}

journal_starts() {
    docker run --rm --pull never --network none --platform "$platform" --read-only \
        --cap-drop ALL --user 10001:10001 \
        --mount "type=volume,src=${STATE_ID}_journal,dst=/state/journal,readonly" \
        --entrypoint /bin/cat "$daemon_ref" /state/journal/daemon.jsonl |
        jq -se --arg manifest "$APPROVED_MANIFEST_SHA256" --arg first "$1" --arg second "${2:-}" '
            map(select(.event == "start")) |
            all(.manifest_sha256 == $manifest) and
            (map(.container_id) == ([$first, $second] | map(select(length > 0))))
        ' >/dev/null
}

record_rootful_probe() {
    "$@" 2>&1 | tee "$scratch/socket.log"
    report "Rootful Docker socket probe accepted ($platform)."
    report "\`\`\`text"
    report "$(grep '^uid=' "$scratch/socket.log")"
    report "\`\`\`"
}

prepare_install() {
    export RELEASE_DIR="$scratch/install" INSTALL_ACTION=install
    mkdir -m 0755 "$RELEASE_DIR"
    install -m 0644 "$scratch/good/release.json" "$RELEASE_DIR/"
    install_preflight "$scratch/good"
}

publish_image_variant() {
    local ref=$1 variant="$registry_repo/$2:smoke-$3" digest
    printf 'FROM %s\nLABEL org.qarness.smoke.case=%s\n' "$ref" "$3" |
        docker buildx build --platform "$platform" --provenance=false --sbom=false \
            --network none --tag "$variant" --push --file - "$repo" >&2
    digest=$(docker buildx imagetools inspect "$variant" --format '{{json .Manifest}}' |
        jq -er '.digest | select(test("^sha256:[0-9a-f]{64}$"))')
    printf '%s@%s\n' "${variant%:*}" "$digest"
}

reject_daemon() (
    local case_name=$1 input=$2 reason=$3
    local approved status code="${7:-IMAGE_REF_INVALID}" log="$scratch/$case_name.log"
    export daemon_ref=$4 platform=$5
    export PIN_FILE="$scratch/$case_name.sha256" INSTALL_ACTION=update RELEASE_DIR="$scratch/$case_name-release"
    approved=$(manifest_hash "$input")
    if [[ "$code" == MANIFEST_NOT_APPROVED ]]; then approved=$APPROVED_MANIFEST_SHA256; fi
    printf '%s\n' "$approved" > "$PIN_FILE"
    mkdir -m 0755 "$RELEASE_DIR"
    install -m 0644 "$input/release.json" "$RELEASE_DIR/"

    APPROVED_MANIFEST_SHA256=$approved e01_start "$input" "${6:-}"
    docker update --restart=no qarness-daemon >/dev/null
    status=$(timeout 30s docker wait qarness-daemon) || fail "$case_name: daemon did not exit"
    docker logs qarness-daemon > "$log" 2>&1
    if [[ "$status" != 1 ]] || grep -Fq '"ready"' "$log" ||
        ! grep -Fxq "error $code: $reason" "$log"; then
        cat "$log" >&2
        fail "$case_name: expected $code before ready, exit status was $status"
    fi
    docker rm qarness-daemon >/dev/null
    report "| $case_name | Daemon start ($code, no ready) |"
)

daemon_counterexamples() {
    local tc variant other_daemon
    tc=$(jq -er '.images.tc' "$scratch/good/release.json")
    # A distinct manifest avoids the duplicate-digest check and reaches the role-label check.
    variant=$(publish_image_variant "$tc" review role-swap)
    # shellcheck disable=SC2016
    release_case daemon-role-swap '.images.review = $ref' "$variant"
    check_target "$scratch/daemon-role-swap"
    docker image pull --platform "$platform" "$variant"
    reject_daemon daemon-role-swap "$scratch/daemon-role-swap" \
        'review image has an incorrect role label' "$daemon_ref" "$platform"

    # Exercise the daemon independently after the approved images have been pulled.
    reject_daemon daemon-platform-mismatch "$scratch/platform-mismatch" \
        'daemon image platform differs from release' "$daemon_ref" "$platform"

    reject_daemon daemon-manifest-changed "$scratch/manifest-bytes-changed" \
        'manifest hash differs from the approved hash' "$daemon_ref" "$platform" '' MANIFEST_NOT_APPROVED

    other_daemon=$(publish_image_variant "$daemon_ref" daemon digest-mismatch)
    docker image pull --platform "$platform" "$other_daemon"
    reject_daemon daemon-digest-mismatch "$scratch/good" \
        'daemon was not started from its release digest' "$other_daemon" "$platform"
    reject_daemon daemon-hostname-override "$scratch/good" \
        "expected Docker's default container hostname" "$daemon_ref" "$platform" override-hostname
}

install_release() {
    export platform daemon_ref HOST_OS=Linux RUNTIME=docker_dedicated ORIGIN=https://example.invalid
    export STATE_ID="$name"
    daemon_ref=$(jq -er '.images.daemon' "$scratch/good/release.json")

    ensure_images_absent
    external_verify "$scratch/good" "$APPROVED_MANIFEST_SHA256"
    check_target "$scratch/good"
    path_pull "$scratch/good"
    uv run --locked --offline python deploy/daemon/images.py check --digests "$scratch/digests.json" \
        --platform "$platform" --local

    if [[ "$daemon_start" == 1 ]]; then
        local first second
        daemon_counterexamples
        report ""
        record_rootful_probe e01_start "$scratch/good"
        wait_ready
        first=$(docker inspect --format '{{.Id}}' qarness-daemon)
        docker exec qarness-daemon qarness-runner --version
        docker exec qarness-daemon qarness-runner daemon selftest
        journal_starts "$first"
        docker stop qarness-daemon >/dev/null
        docker rm qarness-daemon >/dev/null
        export INSTALL_ACTION=update
        e01_start "$scratch/good"
        wait_ready
        second=$(docker inspect --format '{{.Id}}' qarness-daemon)
        [[ "$first" != "$second" ]]
        journal_starts "$first" "$second"
        report 'Daemon ready, worker selftest passed, and both distinct starts survived journal reuse.'
    else
        record_rootful_probe socket_probe "$scratch/good"
        docker run -d --name qarness-daemon --pull never --platform "$platform" --network none \
            --read-only --cap-drop ALL --security-opt no-new-privileges \
            --entrypoint /bin/sleep "$daemon_ref" 300 >/dev/null
        assert_container_network qarness-daemon none
        docker exec qarness-daemon qarness-runner --version
        report 'Daemon start, worker selftest, and journal recreation are gated by QARNESS_SMOKE_DAEMON_START.'
    fi
}
