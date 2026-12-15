# E01 arch-epic-daemon-connection-readiness.md, "릴리스 신뢰키 전달" from qarness planning repo a57da4e (formerly vault 55bfc06).
(
set -eu
case "$TRUST_DIR" in /*) ;; *) exit 1 ;; esac
case "$RELEASE_DIR" in /*) ;; *) exit 1 ;; esac
cmp release.json "$RELEASE_DIR/release.json"
cmp release.sig "$RELEASE_DIR/release.sig"
case "$TRUST_ACTION" in
  install|rotate) mkdir -m 0700 "$TRUST_DIR" ;;
  reuse) test -d "$TRUST_DIR" || { echo TRUST_CONFIG_INVALID >&2; exit 1; } ;;
  *) exit 1 ;;
esac
TRUST_DIR=$(cd -P "$TRUST_DIR" && pwd -P)
RELEASE_DIR=$(cd -P "$RELEASE_DIR" && pwd -P)
case "$TRUST_DIR/" in "$RELEASE_DIR/"*) exit 1 ;; esac
case "$RELEASE_DIR/" in "$TRUST_DIR/"*) exit 1 ;; esac
TRUST_FILE=$TRUST_DIR/anchors.json
if [ "$TRUST_ACTION" != reuse ]; then
  umask 077
  jq -n --arg id "$TRUSTED_KEY_ID" --arg fp "$TRUSTED_SPKI_SHA256" --rawfile pem trusted.pem \
    '{keys:[{key_id:$id, public_key_pem:$pem, spki_sha256:$fp}]}' > "$TRUST_FILE"
  chmod 0444 "$TRUST_FILE"
fi
test -f "$TRUST_FILE" && ! test -L "$TRUST_FILE" || { echo TRUST_CONFIG_INVALID >&2; exit 1; }
jq -er 'select((.keys | length) == 1) | .keys[0].public_key_pem | strings' \
  "$TRUST_FILE" > anchor.pem || { echo TRUST_CONFIG_INVALID >&2; exit 1; }
"$OPENSSL" pkey -pubin -in anchor.pem -outform DER -out anchor.der \
  || { echo TRUST_CONFIG_INVALID >&2; exit 1; }
test "$("$OPENSSL" dgst -sha256 -r anchor.der | cut -d ' ' -f 1)" = "$TRUSTED_SPKI_SHA256" \
  || { echo TRUST_PIN_MISMATCH >&2; exit 1; }
jq -e --arg id "$TRUSTED_KEY_ID" --arg fp "$TRUSTED_SPKI_SHA256" \
  '.keys[0].key_id == $id and .keys[0].spki_sha256 == $fp' \
  "$TRUST_FILE" >/dev/null || { echo TRUST_PIN_MISMATCH >&2; exit 1; }
endpoint=${DOCKER_HOST:-}
if [ -n "${DOCKER_CONTEXT:-}" ] || [ -z "$endpoint" ]; then
  endpoint=$(docker context inspect "$(docker context show)" --format '{{(index .Endpoints "docker").Host}}')
fi
case "$endpoint" in unix:///*) ;; *) exit 1 ;; esac
case "$HOST_OS/$RUNTIME" in
  macOS/docker_desktop) ENGINE_SOCKET=/var/run/docker.sock ;;
  Linux/docker_rootless|Linux/docker_dedicated) ENGINE_SOCKET=${endpoint#unix://} ;;
  *) exit 1 ;;
esac
engine_id=$(docker info --format '{{.ID}}')
api=$(docker version --format '{{.Server.APIVersion}}')
test -n "$engine_id"
qarness_socket_probe() {
  probe=$1
  shift
  docker run --rm --pull never --platform "$platform" --network none \
    --user 10001:10001 "$@" --read-only --cap-drop ALL --security-opt no-new-privileges \
    --mount "type=bind,src=$ENGINE_SOCKET,dst=/engine/docker.sock" \
    --entrypoint /opt/venv/bin/python "$daemon_ref" -I -c "$probe" "$api" "$engine_id"
}
socket_gid=$(qarness_socket_probe '
import os, stat, sys
p = "/engine/docker.sock"
s = os.stat(p)
print(f"uid={s.st_uid} gid={s.st_gid} mode={stat.S_IMODE(s.st_mode):04o}", file=sys.stderr)
if not stat.S_ISSOCK(s.st_mode) or s.st_mode & stat.S_IWOTH:
    raise SystemExit("unsafe engine socket")
if not os.access(p, os.W_OK):
    if s.st_gid in (10001, 65534) or not s.st_mode & stat.S_IWGRP:
        raise SystemExit("socket_unavailable")
    print(s.st_gid)')
set --
if [ -n "$socket_gid" ]; then set -- --group-add "$socket_gid"; fi
qarness_socket_probe '
import http.client, json, os, socket, sys
print(f"uid={os.geteuid()} gid={os.getegid()} groups={os.getgroups()}")
def get(path):
    c = http.client.HTTPConnection("localhost", timeout=3)
    c.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.sock.settimeout(3)
    c.sock.connect("/engine/docker.sock")
    c.request("GET", path)
    r = c.getresponse()
    if r.status != 200:
        raise SystemExit("socket_unavailable")
    data = r.read()
    c.close()
    return data
if get("/_ping").strip() != b"OK" or json.loads(get("/v" + sys.argv[1] + "/info"))["ID"] != sys.argv[2]:
    raise SystemExit("engine check failed")' "$@"
# 업데이트·서명키 교체는 여기까지 사전 검사한 뒤 기존 세션을 닫고 기존 대몬 컨테이너만 제거한다.
docker run -d --name qarness-daemon --restart unless-stopped --pull never \
  --user 10001:10001 "$@" --cap-drop ALL --security-opt no-new-privileges \
  --platform "$platform" --read-only --tmpfs /tmp --tmpfs /run \
  --env DOCKER_HOST=unix:///engine/docker.sock --env "QARNESS_STATE_ID=$STATE_ID" \
  --mount "type=bind,src=$ENGINE_SOCKET,dst=/engine/docker.sock" \
  --mount "type=bind,src=$TRUST_FILE,dst=/trust/anchors.json,readonly" \
  --mount "type=bind,src=$RELEASE_DIR,dst=/release,readonly" \
  --mount "type=volume,src=${STATE_ID}_keys,dst=/state/keys" \
  --mount "type=volume,src=${STATE_ID}_journal,dst=/state/journal" \
  --mount "type=volume,src=${STATE_ID}_evidence,dst=/state/evidence" \
  "$daemon_ref" daemon start --origin "$ORIGIN" \
  --host-os "$HOST_OS" --runtime "$RUNTIME" \
  --anchors /trust/anchors.json --channel "$APPROVED_CHANNEL" \
  --expect-key-id "$TRUSTED_KEY_ID" --expect-spki-sha256 "$TRUSTED_SPKI_SHA256" \
  --expect-manifest-sha256 "$APPROVED_MANIFEST_SHA256"
if [ "$TRUST_ACTION" = install ]; then
  docker exec -it qarness-daemon qarness-runner daemon connect
fi
)
