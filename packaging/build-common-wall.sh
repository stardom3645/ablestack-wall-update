#!/usr/bin/env bash
set -euo pipefail
umask 077

if (( $# > 2 )); then
    printf '사용법: %s [승인 목록 경로 [결과 저장 경로]]\n' "${0##*/}" >&2
    exit 2
fi

package_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
wall_dir=/usr/share/ablestack/ablestack-wall
input_dir=${1:-"$wall_dir/tools/wall-package"}
if [[ ! -d "$input_dir" ]]; then
    printf '패키징 승인 목록 경로를 찾을 수 없습니다: %s\n' "$input_dir" >&2
    exit 1
fi
input_dir=$(cd -- "$input_dir" && pwd -P)
output_dir=$(cd -- "${2:-/var/tmp}" && pwd -P)
inventory=$(mktemp)
step='사전 점검'
finish() {
    local result=$?
    rm -f -- "$inventory"
    if (( result != 0 )); then
        printf '\n%s 단계에서 중단됐습니다. 위 오류 내용을 확인하세요.\n' "$step" >&2
    fi
}
trap finish EXIT

args=(
    --release europa --root / --template-id europa-ccvm-template
    --probe-versions --profile wall-reconfigure
    --reconfigure-plan "$input_dir/reconfigure-plan.json"
    --common-seed-dir "$wall_dir/grafana/data"
)

printf '[1/3] Europa 템플릿과 승인 목록을 확인합니다.\n' >&2
"$package_dir/package-wall.sh" preflight "${args[@]}" > "$inventory"
step='번들 생성'
printf '[2/3] Wall 번들을 생성합니다. 저장 위치: %s\n' "$output_dir" >&2
bundle=$("$package_dir/package-wall.sh" build "${args[@]}" --inventory "$inventory" --output-dir "$output_dir")
step='번들 검증'
printf '[3/3] 생성된 번들의 파일과 체크섬을 검증합니다.\n' >&2
"$package_dir/package-wall.sh" verify "$bundle" >&2

step='적용 도구 포함'
update_dir="$(dirname -- "$package_dir")/update"
mkdir -p -- "$bundle/packaging/lib" "$bundle/update"
cp -- "$package_dir"/lib/{policy,product_defaults,product_seed,seed_content,source_io,source_safety,wall_bundle}.py \
    "$bundle/packaging/lib/"
cp -- "$update_dir"/{update-wall.sh,wall_update.py,site_ports.py,config_wall-site-ports.patch} "$bundle/update/"
"$bundle/update/update-wall.sh" apply --help >/dev/null

printf '\n패키징과 검증을 완료했습니다.\n결과 폴더:\n' >&2
printf '%s\n' "$bundle"
printf '구성: wall-payload.tar.gz, manifest.json, SHA256SUMS, 적용 도구\n' >&2

bundle_name=${bundle##*/}

{
    printf '\n1. 템플릿에서 번들 폴더 복사 (TARGET_CCVM을 대상 주소로 변경)\n\n'
    printf '   scp -pr %q root@TARGET_CCVM:/var/tmp/\n' "$bundle"
    printf '\n2. 대상 CCVM의 root 터미널에서 적용\n\n'
    printf '   cd %q &&\n' "/var/tmp/$bundle_name"
    printf '   ./update/update-wall.sh apply .\n'
    printf '\n3. 적용 성공 후 브라우저에서 Cube Cockpit을 열고 모니터링 센터 구성을 실행하세요.\n'
} >&2
