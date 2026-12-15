#!/usr/bin/env bash
set -euo pipefail

registry_image=registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373
buildkit_image=moby/buildkit@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c
binfmt_image=tonistiigi/binfmt@sha256:400a4873b838d1b89194d982c45e5fb3cda4593fbfd7e08a02e76b03b21166f0
registry_repo=ghcr.io/jongseonkim/qarness-runner/test
missing_ref="$registry_repo/daemon@sha256:$(printf '%064d' 0)"

# Block both families before replacing DNS resolution. Keep the filter in place
# until the registry, name mapping and trust have all been removed.
block_egress() {
    local fw hook
    for fw in iptables ip6tables; do
        sudo "$fw" -w -N "$chain"
        touch "$scratch/$fw.created"
        if [[ "$fw" == iptables ]]; then
            sudo "$fw" -w -A "$chain" -o "br-${network:0:12}" -d "$registry_ip" -p tcp --dport 443 -j ACCEPT
            sudo "$fw" -w -A "$chain" -i "br-${network:0:12}" -s "$registry_ip" -p tcp --sport 443 \
                -m conntrack --ctstate ESTABLISHED --ctdir REPLY -j ACCEPT
        fi
        sudo "$fw" -w -A "$chain" -j REJECT
        for hook in OUTPUT FORWARD; do
            sudo "$fw" -w -I "$hook" 1 -j "$chain"
            touch "$scratch/$fw.$hook"
        done
    done
    assert_egress_hooks
}

assert_egress_hooks() {
    local fw hook rules
    for fw in iptables ip6tables; do
        for hook in OUTPUT FORWARD; do
            rules=$(sudo "$fw" -w -S "$hook")
            [[ $(sed -n '2p' <<< "$rules") == "-A $hook -j $chain" ]] ||
                fail "$fw $hook no longer starts with the registry isolation rule"
        done
    done
}

unblock_egress() {
    local fw hook rc=0
    for fw in iptables ip6tables; do
        [[ -f "$scratch/$fw.created" ]] || continue
        for hook in FORWARD OUTPUT; do
            if [[ -f "$scratch/$fw.$hook" ]]; then
                sudo "$fw" -w -D "$hook" -j "$chain" || rc=1
            fi
        done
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
    registry_ip=$(docker inspect "$registry" --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
    uv run --locked python - "$registry_ip" "$bridge_subnet" <<'PY'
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

map_registry() {
    [[ $(getent ahosts ghcr.io | awk '{print $1}' | sort -u) != "$registry_ip" ]]
    cp /etc/hosts "$scratch/hosts.original"
    if awk '{ sub(/#.*/, ""); for (i=2; i<=NF; i++) if ($i == "ghcr.io") found=1 }
             END { exit !found }' "$scratch/hosts.original"; then
        fail "expected no existing ghcr.io mapping in /etc/hosts"
    fi
    sudo test ! -e "$engine_trust"
    sudo mkdir -p /etc/docker/certs.d
    sudo mkdir "$engine_trust"
    touch "$scratch/trust.created"
    sudo install -m 0644 "$scratch/ca.crt" "$engine_trust/ca.crt"
    touch "$scratch/hosts.changed"
    printf '\n%s ghcr.io\n' "$registry_ip" | sudo tee -a /etc/hosts >/dev/null
    [[ $(getent ahosts ghcr.io | awk '{print $1}' | sort -u) == "$registry_ip" ]]
    export SSL_CERT_FILE="$scratch/ca.crt" SSL_CERT_DIR="$scratch/empty-ca-dir"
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
    local routes
    printf '[registry."ghcr.io"]\n  ca = ["%s"]\n' "$SSL_CERT_FILE" > "$scratch/buildkitd.toml"
    docker buildx create --name "$publisher" --driver docker-container \
        --driver-opt "image=$buildkit_image" --driver-opt "network=$network" \
        --buildkitd-config "$scratch/buildkitd.toml" >/dev/null
    # Buildx inspect includes the full PEM in its output. Keep it with the temporary CA.
    docker buildx inspect --bootstrap "$publisher" >"$scratch/publisher.log" 2>&1 ||
        fail "isolated BuildKit failed to start"
    publisher_node="buildx_buildkit_${publisher}0"
    routes=$(docker exec "$publisher_node" ip -4 route)
    # BusyBox ip may ignore the "show default" selector.
    if grep -q '^default[[:space:]]' <<< "$routes"; then
        fail "isolated BuildKit has a default route"
    fi
    docker exec "$publisher_node" cat /etc/buildkit/certs/ghcr.io/ca.crt > "$scratch/builder-ca.crt"
    [[ $(fingerprint "$scratch/builder-ca.crt") == "$(fingerprint "$SSL_CERT_FILE")" ]]
}

assert_registry_clients() {
    local builder_ip
    builder_ip=$(docker inspect "$publisher_node" --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
    sudo cat "$engine_trust/ca.crt" > "$scratch/engine-ca.crt"
    [[ $(fingerprint "$scratch/engine-ca.crt") == "$(fingerprint "$SSL_CERT_FILE")" ]]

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
    local fw blocked
    for fw in iptables ip6tables; do
        blocked=$(sudo "$fw" -w -nvxL "$chain" | awk '$3 == "REJECT" {sum += $1} END {print sum+0}')
        report "$fw non-registry traffic rejected: $blocked packets."
    done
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
    assert_egress_hooks
    egress_counts
    report 'Real GHCR writes: 0. The TLS registry logged all three test uploads on the private bridge.'
}
