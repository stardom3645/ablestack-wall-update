#!/usr/bin/env bash
set -euo pipefail
umask 077

tools_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
archive=$(mktemp)
trap 'rm -f -- "$archive"' EXIT

printf 'GitHub에서 최신 Wall 도구를 받습니다.\n' >&2
wget -nv -O "$archive" https://github.com/stardom3645/ablestack-wall-update/archive/refs/heads/main.tar.gz
tar -tzf "$archive" >/dev/null
tar --no-same-owner --strip-components=1 -Uxzf "$archive" -C "$tools_dir" \
    ablestack-wall-update-main/packaging ablestack-wall-update-main/update

"$tools_dir/packaging/build-common-wall.sh" "$@"
