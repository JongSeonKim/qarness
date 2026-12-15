#!/usr/bin/env bash
set -euo pipefail

# E01 puts approval, probe, run, and interactive pairing in one fenced block. Take verbatim
# slices and fail if a boundary moves. Only standalone socket measurements omit the approval preflight.
e01_socket_script() {
    local start=$1 stop=$2
    awk -v start="$start" -v stop="$stop" '
        index($0, start) == 1 { active = 1 }
        active && index($0, stop) == 1 { found = 1; exit }
        active { print }
        END { if (!found) exit 1 }
    ' "$repo/daemon/tests/e01/socket_run.sh"
}

socket_probe() {
    if [[ $# == 0 ]]; then
        local block
        block=$(e01_socket_script 'endpoint=' 'docker run -d --name qarness-daemon')
        printf 'set -eu\n%s\n' "$block" | sh
    else
        e01_install_prefix "$1" 'docker run -d --name qarness-daemon'
    fi
}

e01_install_prefix() (
    cd "$1" || exit
    local block
    block=$(e01_socket_script '(' "$2") || exit
    if [[ ${3:-} == override-hostname ]]; then
        block=$(printf '%s\n' "$block" |
            sed 's/^docker run -d --name qarness-daemon /docker run -d --name qarness-daemon --hostname qarness-x /')
    fi
    printf '%s\n)\n' "$block" | sh
)

install_preflight() {
    e01_install_prefix "$1" 'endpoint='
}

e01_start() {
    e01_install_prefix "$1" 'if [ "$INSTALL_ACTION" = install ]; then' "${2:-}"
    assert_container_network qarness-daemon bridge
}

assert_default_hostname() {
    local fixture="$repo/daemon/tests/e01/socket_run.sh"
    [[ -r "$fixture" ]] || return 1
    if grep -Eq -- '(^|[[:space:]])-(-hostname|-uts|h)([=[:space:]]|$)' "$fixture"; then
        printf '%s\n' 'E01 Docker run must use the default hostname and UTS namespace.' >&2
        return 1
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    repo=$(cd -- "$(dirname -- "$0")/../../.." && pwd)
    export HOST_OS=${1:?expected E01 HOST_OS}
    export RUNTIME=${2:?expected E01 RUNTIME}
    export daemon_ref=${3:?expected a local daemon image}
    export platform=${4:?expected linux/arm64 or linux/amd64}
    socket_probe
fi
