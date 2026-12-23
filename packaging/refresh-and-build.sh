#!/usr/bin/env bash
set -euo pipefail
umask 077

tools_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
archive="$work/wall-tools.tar.gz"

printf 'GitHub에서 최신 Wall 도구를 받습니다.\n' >&2
wget -nv -O "$archive" https://github.com/stardom3645/ablestack-wall-update/archive/refs/heads/main.tar.gz
tar --no-same-owner --strip-components=1 -xzf "$archive" -C "$work" \
    ablestack-wall-update-main/packaging ablestack-wall-update-main/update
test -x "$work/packaging/build-common-wall.sh"
test -x "$work/update/update-wall.sh"
cp -a --remove-destination "$work/packaging" "$work/update" "$tools_dir/"

"$tools_dir/packaging/build-common-wall.sh" "$@"
