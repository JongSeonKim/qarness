#!/usr/bin/env bash
set -euo pipefail

placeholder_contract=$(printf '%064d' 0)

release_sign() {
    local dir=$1 key=$2
    uv run --locked --offline python deploy/daemon/release_sign.py --manifest "$dir/input.json" \
        --key-file "$key" --key-id "$TRUSTED_KEY_ID" --channel test --out "$dir/release.sig"
}

make_release() {
    export TRUSTED_KEY_ID="test-$name" APPROVED_CHANNEL=test
    mkdir "$scratch/good"
    "$OPENSSL" genpkey -algorithm ED25519 -out "$scratch/release.key"
    "$OPENSSL" pkey -in "$scratch/release.key" -pubout -out "$scratch/good/trusted.pem"
    export TRUSTED_SPKI_SHA256
    TRUSTED_SPKI_SHA256=$("$OPENSSL" pkey -pubin -in "$scratch/good/trusted.pem" -outform DER \
        | "$OPENSSL" dgst -sha256 -r | cut -d ' ' -f 1)
    jq -e --arg platform "$platform" --arg version "${tag#v}" --arg contract "$placeholder_contract" '
        {
            protocol: "1.0.0", contract_sha256: $contract, runner_release: $version,
            channel: "test", worker_protocol: "1.0.0", linux_platform: $platform,
            images: (.[$platform] | map_values(.release)),
            cli: {codex: "test", claude: "test"},
            models: {codex: ["test"], claude: ["test"]},
            install_url: "https://example.invalid/qarness-runner"
        }
    ' "$scratch/digests.json" > "$scratch/good/input.json"
    release_sign "$scratch/good" "$scratch/release.key"
    export APPROVED_MANIFEST_SHA256
    APPROVED_MANIFEST_SHA256=$(manifest_hash "$scratch/good")
}

manifest_hash() {
    "$OPENSSL" dgst -sha256 -r "$1/release.json" | cut -d ' ' -f 1
}

external_verify() (
    cd "$1"
    APPROVED_MANIFEST_SHA256=$2 sh "$repo/daemon/tests/e01/host_verify.sh"
)

path_pull() (
    cd "$1"
    sh "$repo/daemon/tests/e01/path_pull.sh"
)

# This is the selected install target in an emulated matrix entry. E01 additionally checks
# the OS and architecture of every pulled image against the signed platform.
check_target() {
    jq -e --arg target "$platform" --arg contract "$placeholder_contract" '
        .linux_platform == $target and .protocol == "1.0.0" and .worker_protocol == "1.0.0" and
        .contract_sha256 == $contract
    ' "$1/release.json" >/dev/null
}

signed_case() {
    local dir="$scratch/$1" filter=$2 ref=${3:-}
    mkdir "$dir"
    cp "$scratch/good/trusted.pem" "$dir/trusted.pem"
    jq -e --arg tag "$tag" --arg index "$index_digest" --arg missing "${missing_ref##*@}" --arg ref "$ref" \
        "$filter" "$scratch/good/release.json" > "$dir/input.json"
    release_sign "$dir" "$scratch/release.key"
}

reject_case() {
    local case_name=$1 expected=$2 approved=$3 actual
    local dir="$scratch/$case_name" log="$scratch/$case_name.log"
    if ! external_verify "$dir" "$approved" > "$log" 2>&1; then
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

signature_counterexamples() {
    local case_name
    for case_name in manifest-bytes-changed bad-signature; do
        cp -R "$scratch/good" "$scratch/$case_name"
        case "$case_name" in
            manifest-bytes-changed) printf '\n' >> "$scratch/$case_name/release.json" ;;
            bad-signature)
                jq --arg bad "$(printf '%086d' 0)" '.signature = $bad' "$scratch/good/release.sig" \
                    > "$scratch/$case_name/release.sig"
                ;;
        esac
        reject_case "$case_name" 'E01 external verify' "$APPROVED_MANIFEST_SHA256"
    done

}

counterexamples() {
    index_digest=$(docker buildx imagetools inspect "$registry_repo/daemon:$tag" --format '{{json .Manifest}}' | jq -er '.digest | ltrimstr("sha256:")')
    signature_counterexamples

    signed_case platform-mismatch '.linux_platform |= if . == "linux/amd64" then "linux/arm64" else "linux/amd64" end'
    signed_case channel-mismatch '.channel = "production"'
    # These jq variables are passed with --arg.
    # shellcheck disable=SC2016
    signed_case role-swap '(.images.tc | split("@")[1]) as $tc |
        .images.review |= (split("@")[0] + "@" + $tc)'
    # shellcheck disable=SC2016
    signed_case tag-instead-of-digest '.images.daemon |= (split("@")[0] + ":" + $tag)'
    # shellcheck disable=SC2016
    signed_case index-instead-of-manifest '.images.daemon |= (split("@")[0] + "@sha256:" + $index)'
    # shellcheck disable=SC2016
    signed_case missing-image '.images.daemon |= (split("@")[0] + "@" + $missing)'

    local case_name expected
    for case_name in platform-mismatch channel-mismatch role-swap tag-instead-of-digest \
        index-instead-of-manifest missing-image; do
        expected='E01 path/index/pull'
        if [[ "$case_name" == platform-mismatch ]]; then expected='Host target check'; fi
        reject_case "$case_name" "$expected" "$(manifest_hash "$scratch/$case_name")"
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

prepare_trust() {
    export RELEASE_DIR="$scratch/install" TRUST_DIR="$scratch/trust-check" TRUST_ACTION=install
    mkdir "$RELEASE_DIR"
    chmod 755 "$RELEASE_DIR"
    install -m 0644 "$scratch/good/"{release.json,release.sig} "$RELEASE_DIR/"
    trust_preflight "$scratch/good"
}

reject_trust() (
    export TRUST_DIR=$2 TRUST_ACTION=$3
    local case_name=$1 expected_code=$4 log="$scratch/$1.log"
    if trust_preflight "$scratch/good" > "$log" 2>&1; then
        fail "$case_name: E01 trust preflight accepted the case"
    fi
    if [[ -n "$expected_code" ]]; then
        grep -Fxq "$expected_code" "$log"
    else
        # The nested-directory guard exits silently, after mkdir and before writing anchors.
        [[ -d "$TRUST_DIR" && ! -e "$TRUST_DIR/anchors.json" && ! -s "$log" ]]
        rmdir "$TRUST_DIR"
    fi
    report "| $case_name | E01 trust preflight${expected_code:+ ($expected_code)} |"
)

trust_counterexamples() {
    local wrong="$scratch/unapproved-anchor" two="$scratch/two-anchors" wrong_fp
    mkdir "$wrong" "$two"
    "$OPENSSL" genpkey -algorithm ED25519 -out "$scratch/unapproved.key"
    "$OPENSSL" pkey -in "$scratch/unapproved.key" -pubout -out "$scratch/unapproved.pem"
    wrong_fp=$("$OPENSSL" pkey -pubin -in "$scratch/unapproved.pem" -outform DER \
        | "$OPENSSL" dgst -sha256 -r | cut -d ' ' -f 1)
    jq --rawfile pem "$scratch/unapproved.pem" --arg fp "$wrong_fp" \
        '.keys[0] |= (.public_key_pem = $pem | .spki_sha256 = $fp)' \
        "$TRUST_DIR/anchors.json" > "$wrong/anchors.json"
    jq -s '.[0].keys += [(.[1].keys[0] | .key_id += "-extra")] | .[0]' \
        "$TRUST_DIR/anchors.json" "$wrong/anchors.json" > "$two/anchors.json"
    chmod 0444 "$wrong/anchors.json" "$two/anchors.json"
    reject_trust unapproved-key "$wrong" reuse TRUST_PIN_MISMATCH
    reject_trust nested-trust-dir "$RELEASE_DIR/trust" install ''
    reject_trust two-anchors "$two" reuse TRUST_CONFIG_INVALID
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
    local approved status log="$scratch/$case_name.log"
    export daemon_ref=$4 platform=$5
    export TRUST_DIR="$scratch/trust-check" TRUST_ACTION=reuse RELEASE_DIR="$scratch/$case_name-release"
    approved=$(manifest_hash "$input")
    external_verify "$input" "$approved"
    mkdir -m 0755 "$RELEASE_DIR"
    install -m 0644 "$input/"{release.json,release.sig} "$RELEASE_DIR/"

    APPROVED_MANIFEST_SHA256=$approved e01_start "$input" "${6:-}"
    docker update --restart=no qarness-daemon >/dev/null
    status=$(timeout 30s docker wait qarness-daemon) || fail "$case_name: daemon did not exit"
    docker logs qarness-daemon > "$log" 2>&1
    if [[ "$status" != 1 ]] || grep -Fq '"ready"' "$log" ||
        ! grep -Fxq "error IMAGE_REF_INVALID: $reason" "$log"; then
        cat "$log" >&2
        fail "$case_name: expected IMAGE_REF_INVALID before ready, exit status was $status"
    fi
    docker rm qarness-daemon >/dev/null
    report "| $case_name | Daemon start (IMAGE_REF_INVALID, no ready) |"
)

daemon_counterexamples() {
    local tc variant other_daemon
    tc=$(jq -er '.images.tc' "$scratch/good/release.json")
    # A distinct manifest avoids the duplicate-digest check and reaches the role-label check.
    variant=$(publish_image_variant "$tc" review role-swap)
    # shellcheck disable=SC2016
    signed_case daemon-role-swap '.images.review = $ref' "$variant"
    check_target "$scratch/daemon-role-swap"
    path_pull "$scratch/daemon-role-swap"
    reject_daemon daemon-role-swap "$scratch/daemon-role-swap" \
        'review image has an incorrect role label' "$daemon_ref" "$platform"

    # The platform mutation from the host rejection is correctly signed. Substitute it
    # after the approved release's pulls to exercise the daemon's independent check.
    reject_daemon daemon-platform-mismatch "$scratch/platform-mismatch" \
        'daemon image platform differs from release' "$daemon_ref" "$platform"

    other_daemon=$(publish_image_variant "$daemon_ref" daemon digest-mismatch)
    docker image pull --platform "$platform" "$other_daemon"
    reject_daemon daemon-digest-mismatch "$scratch/good" \
        'daemon was not started from its release digest' "$other_daemon" "$platform"
    reject_daemon daemon-hostname-override "$scratch/good" \
        "expected Docker's default container hostname" "$daemon_ref" "$platform" override-hostname
}

install_release() {
    export platform daemon_ref HOST_OS=Linux RUNTIME=docker_dedicated ORIGIN=https://example.invalid
    export STATE_ID="$name" TRUST_DIR="$scratch/trust"
    daemon_ref=$(jq -er '.images.daemon' "$scratch/good/release.json")

    ensure_images_absent
    external_verify "$scratch/good" "$APPROVED_MANIFEST_SHA256"
    check_target "$scratch/good"
    path_pull "$scratch/good"
    uv run --locked --offline python deploy/daemon/images.py check --digests "$scratch/digests.json" \
        --platform "$platform" --local

    daemon_owned=1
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
        export TRUST_ACTION=reuse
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
