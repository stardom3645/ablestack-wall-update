#!/usr/bin/env bash
set -euo pipefail

update_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
exec python3 -B "$update_dir/wall_update.py" "$@"
