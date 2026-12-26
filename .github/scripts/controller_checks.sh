#!/usr/bin/env bash
set -euo pipefail

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

# shellcheck disable=SC2329 # Invoked by run_check.
format_hooks() (
    # ESLint fixes imports before Prettier runs. Use a copy so concurrent checks see the original tree.
    local copy="$scratch/format" failed=0
    mkdir "$copy"
    git ls-files -z -- .pre-commit-config.yaml frontend |
        git checkout-index -z --stdin --prefix="$copy/"
    git -C "$copy" init -q
    git -C "$copy" add --force -- .pre-commit-config.yaml frontend
    ln -s "$PWD/frontend/node_modules" "$copy/frontend/node_modules"
    cd "$copy"

    prek run web-eslint --all-files || failed=1
    prek run web-prettier --all-files || failed=1
    exit "$failed"
)

names=() pids=()
run_check() {
    local name=$1
    shift
    "$@" > "$scratch/$name.log" 2>&1 &
    names+=("$name")
    pids+=("$!")
}

run_check ruff-lint ruff check --no-fix backend deploy tests .github/scripts tools/check_repository_boundaries.py
run_check ruff-format ruff format --check backend deploy tests .github/scripts tools/check_repository_boundaries.py
run_check ty ty check backend deploy tests .github/scripts tools/check_repository_boundaries.py
run_check web-eslint-and-prettier format_hooks
run_check web-typecheck prek run web-typecheck --all-files
run_check web-lockfile prek run web-lockfile --all-files
run_check web-api-types prek run web-api-types --all-files
run_check vitest pnpm --dir frontend exec vitest run --passWithNoTests

failed=0
for i in "${!pids[@]}"; do
    status=0
    wait "${pids[$i]}" || status=$?
    printf '\n--- %s (exit %s) ---\n' "${names[$i]}" "$status"
    cat "$scratch/${names[$i]}.log"
    if (( status != 0 )); then
        failed=1
    fi
done
exit "$failed"
