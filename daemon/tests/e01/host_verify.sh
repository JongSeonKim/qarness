set -eu
test -f "$PIN_FILE" && ! test -L "$PIN_FILE" || exit 1
APPROVED_MANIFEST_SHA256=$(cat "$PIN_FILE")
test "${#APPROVED_MANIFEST_SHA256}" = 64
case "$APPROVED_MANIFEST_SHA256" in *[!0-9a-f]*) exit 1 ;; esac
test "$S11_MANIFEST_SHA256" = "$APPROVED_MANIFEST_SHA256"
if command -v sha256sum >/dev/null; then
  hash_line=$(sha256sum release.json)
else
  hash_line=$(shasum -a 256 release.json)
fi
test "${hash_line%% *}" = "$APPROVED_MANIFEST_SHA256"
jq -e --arg p "$APPROVED_PROTOCOL" --arg c "$APPROVED_CONTRACT_SHA256" --arg os "$APPROVED_PLATFORM" '
  .protocol == $p and .contract_sha256 == $c and .linux_platform == $os and
  ($os == "linux/arm64" or $os == "linux/amd64") and
  (.images | keys == ["daemon","review","tc"]) and
  ([.images[] | split("@")[-1]] | unique | length == 3)' release.json >/dev/null
