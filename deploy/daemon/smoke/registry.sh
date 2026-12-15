#!/usr/bin/env bash
set -euo pipefail

registry_image=registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373
buildkit_image=moby/buildkit@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c
binfmt_image=tonistiigi/binfmt@sha256:400a4873b838d1b89194d982c45e5fb3cda4593fbfd7e08a02e76b03b21166f0
registry_repo=ghcr.io/jongseonkim/qarness-runner/test
missing_ref="$registry_repo/daemon@sha256:$(printf '%064d' 0)"

assert_disposable_host() {
    local root=$1
    [[ $(uname -s) == Linux ]] || fail 'full smoke requires a disposable Linux host'
    [[ "${GITHUB_ACTIONS:-}/${RUNNER_ENVIRONMENT:-}/${RUNNER_OS:-}/${ImageOS:-}" == true/github-hosted/Linux/ubuntu24 ]] ||
        fail 'full smoke requires a GitHub-hosted Ubuntu 24.04 runner'
    [[ ! -e "$root/.dockerenv" && ! -e "$root/run/.containerenv" ]] || fail 'full smoke requires the runner VM itself'
}

process_cgroup() {
    local path
    path=$(sed -n 's/^0:://p' "/proc/$1/cgroup")
    [[ "$path" == /* && -d "/sys/fs/cgroup$path" ]] || fail "missing cgroup v2 path for PID $1"
    printf '%s\n' "$path"
}

assert_dns_isolation() {
    if grep -Eq '^hosts:.*[[:space:]](resolve|sss|ldap|nis|wins)([[:space:]]|$)' /etc/nsswitch.conf ||
        [[ -S /run/nscd/socket ]]; then
        fail 'a host name service would delegate DNS outside the registry client cgroups'
    fi
}

prepare_client_scope() {
    local pid process runner_group engine_group
    local -a runner_groups=()
    for process in Runner.Listener Runner.Worker; do
        pid=$(pgrep -x "$process") || fail "could not find $process"
        [[ "$pid" =~ ^[0-9]+$ && $(ps -o uid= -p "$pid" | tr -d ' ') == "$(id -u)" ]] ||
            fail "could not identify $process under the workflow user"
        runner_group=$(process_cgroup "$pid")
        runner_groups+=("$runner_group")
    done

    client_group=$name
    output_groups=("$client_group")
    registry_pids=()
    for process in docker containerd; do
        pid=$(systemctl show --property=MainPID --value "$process.service")
        if [[ "$process" == containerd && "$pid" == 0 ]]; then continue; fi
        [[ "$pid" =~ ^[1-9][0-9]*$ ]] || fail "could not identify $process service"
        engine_group=$(process_cgroup "$pid")
        [[ "$engine_group" != / ]] || fail "$process must have a dedicated service cgroup"
        for runner_group in "${runner_groups[@]}"; do
            [[ "$runner_group/" != "$engine_group/"* ]] || fail 'engine and runner management share a cgroup'
        done
        output_groups+=("${engine_group#/}")
        registry_pids+=("$pid")
    done
    sudo -n mkdir "/sys/fs/cgroup/$client_group"
    touch "$scratch/cgroup.created"
    report "Runner management stays in its original cgroups (UID $(id -u))."
}

in_registry_client_scope() (
    trap - EXIT INT TERM
    local pid
    # Use the invoking shell's actual PID even when $$ still names the parent.
    # shellcheck disable=SC2016
    pid=$(exec sh -c 'printf "%s\n" "$PPID"')
    # sudo and tee start outside the scope, then move this shell alone.
    printf '%s\n' "$pid" | sudo -n tee "/sys/fs/cgroup/$client_group/cgroup.procs" >/dev/null ||
        fail 'could not move registry client into its cgroup'
    [[ $(process_cgroup "$pid") == "/$client_group" ]] || fail 'registry client did not enter its cgroup'
    "$@"
)

# Install reversible jumps for the registry clients and Docker bridges only.
egress_jump() {
    local fw=$1 action=$2 hook=$3 id=$4
    shift 4
    case "$action" in
        add)
            sudo "$fw" -w -I "$hook" 1 "$@" -j "$chain" &&
                touch "$scratch/$fw.$id"
            ;;
        check) sudo "$fw" -w -C "$hook" "$@" -j "$chain" ;;
        remove)
            if [[ -f "$scratch/$fw.$id" ]]; then sudo "$fw" -w -D "$hook" "$@" -j "$chain"; fi
            ;;
    esac
}

egress_jumps() {
    local fw=$1 action=$2 index
    local rc=0
    for index in "${!output_groups[@]}"; do
        egress_jump "$fw" "$action" OUTPUT "output.$index" -m cgroup --path "${output_groups[index]}" || rc=1
    done
    egress_jump "$fw" "$action" FORWARD bridge -i "br-${network:0:12}" || rc=1
    egress_jump "$fw" "$action" FORWARD docker0 -i docker0 || rc=1
    return "$rc"
}

block_egress() {
    local fw
    for fw in iptables ip6tables; do
        sudo "$fw" -w -N "$chain"
        touch "$scratch/$fw.created"
        if [[ "$fw" == iptables ]]; then
            sudo "$fw" -w -A "$chain" -o "br-${network:0:12}" -d "$registry_ip" -p tcp --dport 443 -j ACCEPT
            sudo "$fw" -w -A "$chain" -i "br-${network:0:12}" -s "$registry_ip" -p tcp --sport 443 \
                -m conntrack --ctstate ESTABLISHED --ctdir REPLY -j ACCEPT
        fi
        sudo "$fw" -w -A "$chain" -m limit --limit 4/second --limit-burst 16 \
            -j LOG --log-prefix "$chain " --log-uid
        sudo "$fw" -w -A "$chain" -j REJECT
        egress_jumps "$fw" add
    done
    assert_egress_hooks
}

assert_egress_hooks() {
    local fw hook rules count
    for fw in iptables ip6tables; do
        egress_jumps "$fw" check || fail "$fw is missing a scoped registry isolation rule"
        sudo "$fw" -w -C "$chain" -j REJECT || fail "$fw is missing the non-registry reject rule"
        for hook in OUTPUT FORWARD; do
            count=2
            if [[ "$hook" == OUTPUT ]]; then count=${#output_groups[@]}; fi
            rules=$(sudo "$fw" -w -S "$hook") || fail "could not read $fw $hook rules"
            awk -v chain="$chain" -v count="$count" '
                NR > 1 && NR <= count + 1 && $(NF - 1) == "-j" && $NF == chain { found++ }
                END { exit found != count }
            ' <<< "$rules" || fail "$fw $hook does not start with the scoped isolation rules"
        done
    done
}

unblock_egress() {
    local fw rc=0
    for fw in iptables ip6tables; do
        [[ -f "$scratch/$fw.created" ]] || continue
        egress_jumps "$fw" remove || rc=1
        sudo "$fw" -w -F "$chain" || rc=1
        sudo "$fw" -w -X "$chain" || rc=1
    done
    return "$rc"
}

issue_certificates() {
    local name
    mkdir "$scratch/tls" "$scratch/empty-ca-dir"
    for name in ca wrong; do
        "$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=qarness-smoke-$name" \
            -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign \
            -keyout "$scratch/$name.key" -out "$scratch/$name.crt" 2>"$scratch/certgen.log"
    done
    "$OPENSSL" req -new -newkey rsa:2048 -nodes -subj /CN=ghcr.io \
        -keyout "$scratch/tls/server.key" -out "$scratch/server.csr" 2>"$scratch/certgen.log"
    printf 'subjectAltName=DNS:ghcr.io\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' \
        > "$scratch/server.ext"
    "$OPENSSL" x509 -req -in "$scratch/server.csr" -CA "$scratch/ca.crt" -CAkey "$scratch/ca.key" \
        -CAcreateserial -days 1 -extfile "$scratch/server.ext" -out "$scratch/tls/server.crt"
}

assert_container_network() {
    local container=$1 expected=$2 network_id=${3:-}
    if ! docker container inspect "$container" --format '{{json .}}' | jq -e \
        --arg name "$expected" --arg id "$network_id" '
            .HostConfig.NetworkMode as $mode |
            ($mode == $name or ($id != "" and $mode == $id) or ($name == "bridge" and $mode == "default")) and
            (.NetworkSettings.Networks | keys == [$name] and ($id == "" or .[$name].NetworkID == $id))
        ' >/dev/null; then
        fail "$container must use only the expected $expected network"
    fi
}

registry_up() {
    local bridge_subnet
    network=$(docker network create --internal "$name")
    bridge_subnet=$(docker network inspect "$network" --format '{{(index .IPAM.Config 0).Subnet}}')
    [[ $(docker network inspect "$network" --format '{{.Internal}} {{.EnableIPv6}}') == 'true false' ]]
    registry=$(docker run -d --pull never --name "$name" --network "$network" --network-alias ghcr.io \
        --env REGISTRY_HTTP_ADDR=0.0.0.0:443 \
        --env REGISTRY_HTTP_TLS_CERTIFICATE=/tls/server.crt \
        --env REGISTRY_HTTP_TLS_KEY=/tls/server.key \
        --env REGISTRY_LOG_FORMATTER=json \
        --mount "type=bind,src=$scratch/tls,dst=/tls,readonly" "$registry_image")
    assert_container_network "$registry" "$name" "$network"
    registry_ip=$(docker inspect "$registry" --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
    uv run --locked --offline python - "$registry_ip" "$bridge_subnet" <<'PY'
import ipaddress
import sys

ip = ipaddress.IPv4Address(sys.argv[1])
subnet = ipaddress.IPv4Network(sys.argv[2])
private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
if ip not in subnet or not any(ip in ipaddress.IPv4Network(net) for net in private):
    raise SystemExit("test registry is outside the private Docker bridge")
PY
    [[ $(docker inspect "$registry" --format '{{len .HostConfig.PortBindings}}') == 0 ]]
}

assert_host_route() {
    # The default internal bridge retains a gateway address for host-originated traffic.
    local route
    route=$(ip -4 route get "$registry_ip")
    [[ "$route" == *" dev br-${network:0:12} "* ]] || fail "no direct host route to the internal bridge"
    printf 'Internal bridge route: %s\n' "$route"
}

cutover_registry() {
    local hosts_file=$1 pid
    prepare_client_scope
    block_egress
    map_registry "$hosts_file"
    for pid in "${registry_pids[@]}"; do
        sudo cmp -s "$hosts_file" "/proc/$pid/root/etc/hosts" ||
            fail "registry client PID $pid does not see the mapped hosts file"
    done
    # The Go resolver can reuse pre-cutover hosts entries for five seconds.
    # Wait without making a request that would fall back to blocked DNS.
    sleep 5
}

map_registry() {
    local hosts_file=$1
    cp "$hosts_file" "$scratch/hosts.original"
    if awk '{ sub(/#.*/, ""); for (i=2; i<=NF; i++) if (tolower($i) == "ghcr.io") found=1 }
             END { exit !found }' "$scratch/hosts.original"; then
        fail 'expected no existing ghcr.io mapping in /etc/hosts'
    fi
    sudo test ! -e "$engine_trust"
    sudo mkdir -p /etc/docker/certs.d
    sudo mkdir "$engine_trust"
    touch "$scratch/trust.created"
    sudo install -m 0644 "$scratch/ca.crt" "$engine_trust/ca.crt"
    sudo cmp -s "$engine_trust/ca.crt" "$scratch/ca.crt" || fail 'Docker Engine CA differs from the job CA'
    touch "$scratch/hosts.changed"
    printf '\n%s ghcr.io\n' "$registry_ip" | sudo tee -a "$hosts_file" >/dev/null
    export SSL_CERT_FILE="$scratch/ca.crt" SSL_CERT_DIR="$scratch/empty-ca-dir"
}

assert_registry_address() {
    [[ $(getent ahosts ghcr.io | awk '{print $1}' | sort -u) == "$registry_ip" ]] ||
        fail 'ghcr.io does not resolve exclusively to the trial registry'
}

fingerprint() {
    "$OPENSSL" x509 -in "$1" -outform DER | "$OPENSSL" dgst -sha256 -r | cut -d ' ' -f 1
}

assert_registry_tls() {
    local peer
    curl -q --noproxy '*' --silent --show-error --fail --connect-timeout 3 \
        --retry 10 --retry-connrefused --cacert "$SSL_CERT_FILE" --capath "$SSL_CERT_DIR" \
        https://ghcr.io/v2/ >/dev/null
    peer=$("$OPENSSL" s_client -connect ghcr.io:443 -servername ghcr.io -verify_hostname ghcr.io \
        -verify_return_error -CAfile "$SSL_CERT_FILE" -no-CApath -no-CAstore </dev/null 2>"$scratch/tls.log")
    printf '%s\n' "$peer" > "$scratch/peer.pem"
    [[ $(fingerprint "$scratch/peer.pem") == "$(fingerprint "$scratch/tls/server.crt")" ]]
    if "$OPENSSL" s_client -connect ghcr.io:443 -servername ghcr.io -verify_hostname ghcr.io \
        -verify_return_error -CAfile "$scratch/wrong.crt" -no-CApath -no-CAstore \
        </dev/null >"$scratch/wrong-ca.log" 2>&1; then
        fail "TLS accepted an unrelated CA"
    fi
    grep -q 'certificate verify failed' "$scratch/wrong-ca.log"
    printf 'TLS verified for ghcr.io at %s. Server SHA-256 %s. Job CA SHA-256 %s. Wrong CA rejected.\n' \
        "$registry_ip" "$(fingerprint "$scratch/peer.pem")" "$(fingerprint "$SSL_CERT_FILE")"
}

expect_registry_not_found() {
    if "$@" >"$scratch/not-found.log" 2>&1; then
        fail "the deliberately missing registry image resolved"
    fi
    if ! grep -Eqi 'manifest unknown|not found' "$scratch/not-found.log"; then
        cat "$scratch/not-found.log" >&2
        fail "registry client failed before a manifest lookup"
    fi
}

publisher_up() {
    local routes image_id
    image_id=$(docker image inspect "$buildkit_image" --format '{{.Id}}')
    printf '[registry."ghcr.io"]\n  ca = ["%s"]\n' "$scratch/ca.crt" > "$scratch/buildkitd.toml"
    docker buildx create --name "$publisher" --driver docker-container \
        --driver-opt "image=$buildkit_image" --driver-opt "network=$network" \
        --buildkitd-config "$scratch/buildkitd.toml" >/dev/null
    # Buildx inspect includes the full PEM in its output. Keep it with the temporary CA.
    docker buildx inspect --bootstrap "$publisher" >"$scratch/publisher.log" 2>&1 ||
        fail "isolated BuildKit failed to start"
    publisher_node="buildx_buildkit_${publisher}0"
    assert_container_network "$publisher_node" "$name" "$network"
    [[ $(docker inspect "$publisher_node" --format '{{.Image}}') == "$image_id" ]]
    routes=$(docker exec "$publisher_node" ip -4 route)
    # BusyBox ip may ignore the "show default" selector.
    if grep -q '^default[[:space:]]' <<< "$routes"; then
        fail "isolated BuildKit has a default route"
    fi
    docker exec "$publisher_node" cat /etc/buildkit/certs/ghcr.io/ca.crt > "$scratch/builder-ca.crt"
    [[ $(fingerprint "$scratch/builder-ca.crt") == "$(fingerprint "$scratch/ca.crt")" ]]
}

assert_registry_clients() {
    local builder_ip
    builder_ip=$(docker inspect "$publisher_node" --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')

    expect_registry_not_found docker image pull "$missing_ref"
    expect_registry_not_found docker buildx imagetools inspect --raw "$missing_ref"
    printf 'FROM %s\n' "$missing_ref" | expect_registry_not_found docker buildx build \
        --builder "$publisher" --network=none --file - "$repo"
    docker logs "$registry" > "$scratch/preflight.log" 2>&1
    if ! jq -Rse --arg ip "$builder_ip" --arg digest "${missing_ref##*@}" '
        split("\n") | map(fromjson? | select(."http.response.status" == 404 and
          ."http.request.host" == "ghcr.io" and
          ."http.request.uri" == ("/v2/jongseonkim/qarness-runner/test/daemon/manifests/" + $digest)))
        | group_by(."http.request.remoteaddr" | startswith($ip + ":"))
        | length == 2 and (.[0] | length >= 2) and (.[1] | length >= 1)
    ' "$scratch/preflight.log" >/dev/null; then
        jq -Rc 'fromjson? | select(."http.response.status" == 404) |
            {remote: ."http.request.remoteaddr", host: ."http.request.host",
             method: ."http.request.method", path: ."http.request.uri"}' "$scratch/preflight.log" >&2
        fail "registry logs did not confirm all three client probes"
    fi
    echo 'Engine, Buildx imagetools, and isolated BuildKit reached the TLS registry before uploads.'
}

egress_counts() {
    local fw rules blocked rc=0
    for fw in iptables ip6tables; do
        if ! rules=$(sudo "$fw" -w -nvxL "$chain"); then
            printf 'smoke: could not read %s %s counters\n' "$fw" "$chain" >&2
            rc=1
            continue
        fi
        if ! blocked=$(awk '
            $3 == "REJECT" { found=1; if ($1 !~ /^[0-9]+$/) invalid=1; sum += $1 }
            END { if (!found || invalid) exit 1; print sum+0 }
        ' <<< "$rules"); then
            printf 'smoke: missing or invalid %s %s REJECT counter\n' "$fw" "$chain" >&2
            rc=1
            continue
        fi
        report "$fw non-registry traffic rejected: $blocked packets."
        if [[ "$blocked" != 0 ]]; then rc=1; fi
    done
    return "$rc"
}

report_rejected_egress() {
    # Match only this job's rate-limited packet headers, never the full kernel log.
    sudo dmesg --color=never --time-format iso | grep -F "$chain " | tail -n 24 |
        while IFS= read -r packet; do report "$packet"; done
}

registry_summary() {
    local role ref
    docker logs "$registry" > "$scratch/registry.log" 2>&1
    jq -R 'fromjson? | select(has("http.response.status"))' "$scratch/registry.log" > "$scratch/requests.json"
    jq -se --arg prefix '/v2/jongseonkim/qarness-runner/test/' '
        all(.[] | select(."http.request.method" | IN("POST", "PATCH", "PUT", "DELETE"));
            (."http.request.uri" | startswith($prefix)) and ."http.request.host" == "ghcr.io")
    ' "$scratch/requests.json" >/dev/null
    for role in daemon tc review; do
        ref=$(jq -er --arg p "$platform" --arg r "$role" '.[$p][$r].release' "$scratch/digests.json")
        jq -se --arg repo "/v2/${ref#ghcr.io/}" --arg tag "$tag" '
            ($repo | split("@")) as [$path, $digest] |
            any(.[]; ."http.request.method" == "PUT" and ."http.response.status" == 201 and
                ."http.request.uri" == ($path + "/manifests/" + $tag)) and
            any(.[]; ."http.request.method" == "GET" and ."http.response.status" == 200 and
                ."http.request.uri" == ($path + "/manifests/" + $digest))
        ' "$scratch/requests.json" >/dev/null
        report "Registry log recorded the test index upload and selected manifest fetch for $role ($ref)."
    done
}
