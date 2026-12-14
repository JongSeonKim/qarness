#!/usr/bin/env bash
set -euo pipefail

[[ $(uname -s) == Linux ]] || exit 1
repo=$(cd -- "$(dirname -- "$0")/../.." && pwd)
rootless_dir=$(mktemp -d /tmp/qarness-rootless.XXXXXXXX)
rootless_pid=
cleanup() {
    if [[ -n "$rootless_pid" ]]; then
        kill "$rootless_pid" 2>/dev/null || true
        wait "$rootless_pid" || true
    fi
    rm -rf "$rootless_dir"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH
export XDG_RUNTIME_DIR="$rootless_dir/run" DOCKER_CONFIG="$rootless_dir/docker"
mkdir -m 0700 "$XDG_RUNTIME_DIR" "$DOCKER_CONFIG"
printf '{"auths":{}}\n' > "$DOCKER_CONFIG/config.json"
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/docker.sock"
export DOCKERD_ROOTLESS_ROOTLESSKIT_NET=slirp4netns
dockerd-rootless-setuptool.sh check --force
dockerd-rootless.sh --host "$DOCKER_HOST" --data-root "$rootless_dir/data" \
    --exec-root "$rootless_dir/exec" --pidfile "$rootless_dir/dockerd.pid" > "$rootless_dir/dockerd.log" 2>&1 &
rootless_pid=$!
for attempt in {1..30}; do
    if docker info >/dev/null 2>&1; then break; fi
    if [[ "$attempt" == 30 ]] || ! kill -0 "$rootless_pid" 2>/dev/null; then
        cat "$rootless_dir/dockerd.log" >&2
        exit 1
    fi
    sleep 1
done
docker info --format '{{json .SecurityOptions}}' | jq -e 'index("name=rootless") != null' >/dev/null

# Match the daemon's Python base and entrypoint used by the E01 probe. The Engine and all
# layers are disposable and dedicated to this measurement.
mkdir "$rootless_dir/context"
awk '/^FROM .* AS python-base$/ { print "FROM " $2 }' "$repo/deploy/images/daemon/Dockerfile" \
    > "$rootless_dir/context/Dockerfile"
grep -q '^FROM .*@sha256:' "$rootless_dir/context/Dockerfile"
printf 'RUN python -m venv --without-pip /opt/venv\nUSER 10001:10001\n' >> "$rootless_dir/context/Dockerfile"
docker build --tag qarness-rootless-probe "$rootless_dir/context"
platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')
result=accepted
if ! "$repo/tools/smoke/socket.sh" Linux docker_rootless qarness-rootless-probe "$platform" \
    > "$rootless_dir/probe.log" 2>&1; then
    result=rejected
fi
cat "$rootless_dir/probe.log"
{
    echo '### Rootless Docker socket probe'
    printf '\n```text\n'
    cat "$rootless_dir/probe.log"
    printf 'Decision: %s\n```\n' "$result"
} >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
if [[ "$result" == rejected ]]; then
    grep -Eq '^uid=0 gid=0 mode=0600$' "$rootless_dir/probe.log"
    grep -Fxq socket_unavailable "$rootless_dir/probe.log"
fi
