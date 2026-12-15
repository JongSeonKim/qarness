# E01 arch-epic-daemon-connection-readiness.md, "OCI 설치와 자동 시작" from qarness planning repo a57da4e (formerly vault 55bfc06).
set -eu
platform=$(jq -er '.linux_platform' release.json)
channel=$(jq -er '.channel | select(. == "test" or . == "production")' release.json)
test "$channel" = "$APPROVED_CHANNEL"
for role in daemon tc review
do
  repo="ghcr.io/jongseonkim/qarness-runner/$channel/$role"
  ref=$(jq -er --arg role "$role" --arg prefix "$repo@sha256:" '
    .images[$role] | select(startswith($prefix) and
      (ltrimstr($prefix) | length == 64 and test("^[0-9a-f]{64}$")))' release.json)
  raw=$(docker buildx imagetools inspect --raw "$ref")
  printf '%s' "$raw" | jq -e '
    (.mediaType == "application/vnd.oci.image.manifest.v1+json" or
     .mediaType == "application/vnd.docker.distribution.manifest.v2+json") and
    (has("manifests") | not) and (.config.digest | test("^sha256:[0-9a-f]{64}$"))' >/dev/null
  case "$role" in
    daemon) daemon_ref=$ref ;;
    tc) tc_ref=$ref ;;
    review) review_ref=$ref ;;
  esac
done
for ref in "$daemon_ref" "$tc_ref" "$review_ref"
do
  docker image pull --platform "$platform" "$ref"
  test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$ref")" = "$platform"
done
