#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
output="${1:-dist}"
mkdir -p -- "$output"
output="$(cd -- "$output" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
uv venv --python "${QARNESS_BUILD_PYTHON:-3.14}" "$work/venv"
builder="$work/venv/bin/python"
uv pip sync --python "$builder" --require-hashes --only-binary :all: build-requirements.lock
uv build --wheel --no-build-isolation --python "$builder" --out-dir "$work/wheel"
(
    cd -- "$work/wheel"
    files=(qarness_author_mcp-*-py3-none-any.whl)
    test "${#files[@]}" -eq 1
    cp -- "${files[0]}" "$output/"
    cp -- "$OLDPWD/requirements.lock" "$output/"
    cd -- "$output"
    "$builder" - "${files[0]}" requirements.lock <<'PY' > SHA256SUMS
import hashlib
import sys

for filename in sys.argv[1:]:
    with open(filename, 'rb') as artifact:
        print(f'{hashlib.file_digest(artifact, "sha256").hexdigest()}  {filename}')
PY
)
printf 'Verification artifacts in %s\n' "$output"
