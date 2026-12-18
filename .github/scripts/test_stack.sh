#!/usr/bin/env bash
set -euo pipefail

compose=(docker compose -f deploy/compose.ci.yml)

record_time() {
    printf '%s\n' "${EPOCHREALTIME:-}" > "$1" ||
        { echo "::warning title=CI timing telemetry unavailable::Could not record test-stack time." >&2 || :; }
}

case "$1" in
    start)
        state=$(mktemp -d "$RUNNER_TEMP/qarness-compose.XXXXXXXX")
        # Acquire the lock before forking so later steps always wait for this startup.
        exec 9>"$state/lock"
        flock 9
        printf 'QARNESS_CI_COMPOSE_STATE=%s\n' "$state" >> "$GITHUB_ENV"
        (
            status=0
            observer_parent=${BASHPID:-}
            python3 .github/scripts/ci_service_timing.py capture "$state" "$observer_parent" 9>&- &
            record_time "$state/started"
            "${compose[@]}" up -d --wait --wait-timeout 90 9>&- || status=$?
            record_time "$state/returned"
            printf '%s\n' "$status" > "$state/status"
        ) </dev/null >"$state/log" 2>&1 &
        ;;
    ready)
        state=${QARNESS_CI_COMPOSE_STATE:?}
        record_time "$state/ready"
        exec 9<"$state/lock"
        flock 9
        cat "$state/log"
        if ! read -r status < "$state/status"; then
            echo 'Compose startup exited without recording its status.' >&2
            exit 1
        fi
        exit "$status"
        ;;
    down)
        if [[ -n ${QARNESS_CI_COMPOSE_STATE:-} ]]; then
            flock "$QARNESS_CI_COMPOSE_STATE/lock" "${compose[@]}" down -v
        fi
        ;;
    *)
        echo 'Usage: test_stack.sh {start|ready|down}' >&2
        exit 2
        ;;
esac
