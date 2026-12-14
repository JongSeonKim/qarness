#!/bin/sh
# root로 시작하면 Compose 비밀(/run/secrets)을 tmpfs(/run/qarness-secrets)에 모드 0400으로 복사한다.
# 사본 소유자인 앱 사용자(10001)로 권한을 내려 명령을 실행한다.
#
# 스웜 밖의 Compose는 파일 비밀의 uid·gid·mode를 적용하지 않고 호스트 파일 권한(0600, 호스트 사용자)을 그대로 쓴다.
# 그래서 비루트 앱 사용자가 원본을 직접 읽을 수 없다. 비밀 값은 출력하지 않는다.
set -eu

target=/run/qarness-secrets
if ! awk -v target="$target" '$2 == target && $3 == "tmpfs" { found = 1 } END { exit !found }' /proc/mounts; then
    echo "qarness-entrypoint: $target must be a tmpfs mount" >&2
    exit 1
fi

if [ "$(id -u)" = 0 ]; then
    chown 10001:10001 "$target"
    chmod 0700 "$target"
    if [ -d /run/secrets ]; then
        for source in /run/secrets/*; do
            [ -f "$source" ] || continue
            copy="$target/$(basename "$source")"
            cp "$source" "$copy"
            chown 10001:10001 "$copy"
            chmod 0400 "$copy"
        done
    fi
    # 앱 사용자의 HOME으로 바꾼다. root의 HOME(/root)은 앱 사용자가 읽을 수 없다.
    export HOME=/nonexistent USER=qarness
    exec setpriv --reuid=10001 --regid=10001 --clear-groups -- "$@"
fi
exec "$@"
