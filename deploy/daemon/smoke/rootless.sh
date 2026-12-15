#!/usr/bin/env bash
set -euo pipefail

if [[ $(uname -sm) != 'Linux x86_64' ]]; then
    echo 'The pinned rootless Engine probe requires Linux x86_64.' >&2
    exit 1
fi
repo=$(cd -- "$(dirname -- "$0")/../../.." && pwd)
rootless_dir=$(mktemp -d /tmp/qarness-rootless.XXXXXXXX)
rootless_pid=
rootless_profile=
cleanup() {
    if [[ -n "$rootless_pid" ]]; then
        kill "$rootless_pid" 2>/dev/null || true
        wait "$rootless_pid" || true
    fi
    local failed=0
    if [[ -n "$rootless_profile" ]]; then
        sudo -n apparmor_parser --remove "$rootless_profile" || failed=1
    fi
    if ! rm -rf -- "$rootless_dir" 2>/dev/null; then
        sudo -n rm -rf -- "$rootless_dir" || failed=1
    fi
    return "$failed"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

install_archive() {
    local name=$1 sha256=$2 archive="$rootless_dir/$1"
    curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
        --retry 3 --max-time 120 --output "$archive" \
        "https://download.docker.com/linux/static/stable/x86_64/$name"
    printf '%s  %s\n' "$sha256" "$archive" | sha256sum --check
    tar -xzf "$archive" --directory "$rootless_dir/bin" --strip-components=1
}

# Pin the Engine and rootless helpers together so runner image updates cannot mix releases.
mkdir "$rootless_dir/bin"
install_archive docker-29.4.2-2.tgz \
    9ee22b707095046dfc5347ab5bbdc15c60183a0ada955777acbe1ea06c093bce
install_archive docker-rootless-extras-29.4.2-2.tgz \
    0241751356a8a4d8df120ef86c1580908935bc4c8994a34172d7f5856bc67d0c
export PATH="$rootless_dir/bin:$PATH"

# Ubuntu restricts unprivileged user namespaces. Permit only this job's verified RootlessKit.
restriction=/proc/sys/kernel/apparmor_restrict_unprivileged_userns
if [[ -r "$restriction" && $(<"$restriction") == 1 ]]; then
    profile="$rootless_dir/rootlesskit.apparmor"
    cat > "$profile" <<EOF
abi <abi/4.0>,
include <tunables/global>

"$rootless_dir/bin/rootlesskit" flags=(unconfined) {
    userns,
}
EOF
    sudo -n apparmor_parser --replace "$profile"
    rootless_profile=$profile
fi

unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH
export XDG_RUNTIME_DIR="$rootless_dir/run" XDG_CONFIG_HOME="$rootless_dir/config"
export DOCKER_CONFIG="$rootless_dir/docker"
mkdir -m 0700 "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$DOCKER_CONFIG"
printf '{"auths":{}}\n' > "$DOCKER_CONFIG/config.json"
export DOCKER_HOST="unix://$XDG_RUNTIME_DIR/docker.sock"
export DOCKERD_ROOTLESS_ROOTLESSKIT_NET=slirp4netns
dockerd-rootless-setuptool.sh check --force
# The socket probe needs no resource limits or delegated systemd user scope.
# Moby reports this selection as "none" for a rootless Engine.
dockerd-rootless.sh --exec-opt native.cgroupdriver=cgroupfs \
    --host "$DOCKER_HOST" --data-root "$rootless_dir/data" \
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
docker version --format 'Rootless Engine {{.Server.Version}} ({{.Server.Os}}/{{.Server.Arch}})'
cgroup_driver=$(docker info --format '{{.CgroupDriver}}')

# Match the daemon's Python base and entrypoint used by the E01 probe. The Engine and all
# layers are disposable and dedicated to this measurement.
mkdir "$rootless_dir/context"
awk '/^FROM .* AS python-base$/ { print "FROM " $2 }' "$repo/deploy/daemon/images/daemon/Dockerfile" \
    > "$rootless_dir/context/Dockerfile"
grep -q '^FROM .*@sha256:' "$rootless_dir/context/Dockerfile"
printf 'RUN python -m venv --without-pip /opt/venv\nUSER 10001:10001\n' >> "$rootless_dir/context/Dockerfile"
docker build --tag qarness-rootless-probe "$rootless_dir/context"
platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')
result=accepted
if ! "$repo/deploy/daemon/smoke/socket.sh" Linux docker_rootless qarness-rootless-probe "$platform" \
    > "$rootless_dir/probe.log" 2>&1; then
    result=rejected
fi
if ! grep -Eq '^uid=[0-9]+ gid=[0-9]+ mode=[0-7]{4}$' "$rootless_dir/probe.log"; then
    result=unavailable
fi
{
    echo '### Rootless Docker socket probe'
    printf '\nCgroup driver: %s\n\n```text\n' "$cgroup_driver"
    cat "$rootless_dir/probe.log"
    printf 'Decision: %s\n```\n' "$result"
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
case "$result" in
    accepted) ;;
    rejected)
        grep -Fxq 'uid=0 gid=0 mode=0600' "$rootless_dir/probe.log"
        grep -Fxq socket_unavailable "$rootless_dir/probe.log"
        ;;
    unavailable) exit 1 ;;
esac
