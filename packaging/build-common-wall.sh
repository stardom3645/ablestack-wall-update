#!/usr/bin/env bash
set -euo pipefail
umask 077

if (( $# > 2 )); then
    printf 'Usage: %s [APPROVED_INPUT_DIR [OUTPUT_DIR]]\n' "${0##*/}" >&2
    exit 2
fi

package_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
input_dir=${1:-/usr/share/ablestack/ablestack-wall/tools/wall-package}
if [[ ! -d "$input_dir" ]]; then
    printf 'Approved Wall package inputs are missing from %s\n' "$input_dir" >&2
    exit 1
fi
input_dir=$(cd -- "$input_dir" && pwd -P)
output_dir=$(cd -- "${2:-/var/tmp}" && pwd -P)
inventory=$(mktemp)
trap 'rm -f -- "$inventory"' EXIT

args=(
    --release europa --root / --template-id europa-ccvm-template
    --probe-versions --profile wall-reconfigure
    --reconfigure-plan "$input_dir/reconfigure-plan.json"
    --common-seed-dir "$input_dir/common"
)
if [[ -d "$input_dir/serving" ]]; then
    args+=(--serving-tls-dir "$input_dir/serving")
fi

printf 'Checking Europa template and approved inputs\n' >&2
"$package_dir/package-wall.sh" preflight "${args[@]}" > "$inventory"
printf 'Building Wall bundle in %s\n' "$output_dir" >&2
bundle=$("$package_dir/package-wall.sh" build "${args[@]}" --inventory "$inventory" --output-dir "$output_dir")
"$package_dir/package-wall.sh" verify "$bundle" >&2
printf '%s\n' "$bundle"
