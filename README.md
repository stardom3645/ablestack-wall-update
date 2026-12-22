# ABLESTACK Wall Update

ABLESTACK Wall packaging and update tools.

Wall 공통 번들은 Europa CCVM 템플릿의 실파일과 승인된 `org`·`gfs` 제품 DB 한 쌍으로 생성합니다. 대상 Diplo·Europa CCVM의 설정·포트·프로토콜·데이터 경로는 보존합니다.

- [docs/](docs/)에는 [설계 문서](docs/DIPLO_WALL_UPDATE_DESIGN.md)와 문서가 참조하는 포트 조사 자료가 있습니다.
- [packaging/](packaging/)에는 [패키징 도구](packaging/package-wall.sh)가 있습니다. [CCVM 패키징 안내](docs/PACKAGING.md)와 [제품 기본값·Grafana 기본 콘텐츠](docs/PRODUCT-DEFAULTS.md)를 참고합니다.
- [update/](update/)의 `update-wall.sh apply`는 번들 검증, 사이트 포트 사전 점검, 백업, CCVM 제품 파일 교체를 수행합니다. `prepare`는 파일 교체 없이 포트 프로필만 저장합니다. [대상 CCVM 적용과 Cockpit 재구성](docs/SITE-PORT-PREFLIGHT.md)

## Europa 템플릿에서 공통 번들 만들기

Europa CCVM 템플릿에서 관리자로 실행합니다. 아래 명령은 같은 Bash 세션에서 실행합니다. 기존 설치 파일과 서비스는 유지하고, 작업 파일은 `/var/tmp` 아래에 만듭니다. Python 3.9 이상, PyYAML, OpenSSL, `curl`이 필요합니다.

### 1. 공개 Release 도구 내려받기

```bash
umask 077
wall_work=$(mktemp -d /var/tmp/ablestack-wall-package.XXXXXXXX)
cd "$wall_work"
mkdir -m 0700 common serving output

curl -fL --retry 2 \
  https://github.com/stardom3645/ablestack-wall-update/releases/download/tools-v0.1.0/ablestack-wall-tools-v0.1.0.tar.gz \
  -o wall-tools.tar.gz &&
  printf '%s  %s\n' \
    d685b4a1cc3fc8a720d0568ebb6c32d45c0a37ea875c18c285874f7ba09e377f wall-tools.tar.gz \
    | sha256sum -c - &&
  tar --no-same-owner -xzf wall-tools.tar.gz &&
  wall_tool="$wall_work/ablestack-wall-tools-v0.1.0/packaging/package-wall.sh" &&
  printf '작업 경로: %s\n' "$wall_work"
```

### 2. 승인된 최신 공용 DB와 TLS 파일 배치하기

사내 경로에서 받은 입력 파일을 출력된 작업 경로에 아래 이름으로 복사합니다. 파일은 패키징용 사본이며 템플릿의 기존 Grafana 파일을 교체할 필요가 없습니다.

```text
$wall_work/
├── common/
│   ├── grafana_org.db
│   └── grafana_gfs.db
├── serving/
│   ├── wall.crt
│   └── wall.key
└── reconfigure-plan.json
```

`reconfigure-plan.json`에는 현재 Europa 템플릿에서 검토한 제품 파일의 해시와 공용 DB 두 개의 승인 SHA-256, `retain_template_auth: true`가 들어갑니다. 위 절차에서 `wall.crt`와 `wall.key` 해시는 `serving/`에 복사한 파일 기준입니다. 도구가 템플릿의 `grafana/tls/rootCA.crt`를 읽어 서버 인증서와 `ccvm` 이름을 검증합니다. 승인 계획 작성과 입력 변경 시 검토 절차는 [패키징 안내](docs/PACKAGING.md)를 참고합니다.

### 3. 패키징과 체크섬 검증

```bash
chmod 0600 "$wall_work"/common/*.db "$wall_work"/serving/wall.key \
  "$wall_work"/reconfigure-plan.json

wall_args=(
  --release europa --root / --template-id europa-ccvm-template
  --probe-versions --profile wall-reconfigure
  --common-seed-dir "$wall_work/common"
  --serving-tls-dir "$wall_work/serving"
  --reconfigure-plan "$wall_work/reconfigure-plan.json"
)

"$wall_tool" preflight "${wall_args[@]}" > "$wall_work/preflight.inventory.json" &&
  wall_bundle=$("$wall_tool" build "${wall_args[@]}" \
    --inventory "$wall_work/preflight.inventory.json" --output-dir "$wall_work/output") &&
  "$wall_tool" verify "$wall_bundle"
```

검증이 성공하면 `$wall_bundle`에 `wall-payload.tar.gz`, `manifest.json`, `SHA256SUMS`가 생깁니다. 이 디렉터리가 Diplo·Europa 공통 배포 단위입니다.

### 4. 사내 저장소로 복사하고 재검증

아래 SSH 계정, 호스트, 경로를 실제 사내 저장소에 맞춥니다. 예시는 SSH로 접근하는 사내 파일 저장소입니다.

```bash
wall_store='release-user@artifacts.example.internal'
wall_store_dir='/srv/releases/ablestack-wall/europa'
wall_bundle_name=$(basename "$wall_bundle")
wall_remote_bundle="$wall_store_dir/$wall_bundle_name"
printf -v wall_remote_arg '%q' "$wall_remote_bundle"

ssh "$wall_store" "umask 077; mkdir -- $wall_remote_arg" &&
  scp -p "$wall_bundle/SHA256SUMS" "$wall_bundle/manifest.json" \
    "$wall_bundle/wall-payload.tar.gz" "$wall_store:$wall_remote_bundle/" &&
  ssh "$wall_store" "cd -- $wall_remote_arg && sha256sum -c SHA256SUMS"
```

사내 저장소에서 체크섬이 일치하면 `$wall_work`의 임시 파일을 정리합니다. 생산 번들과 승인 입력은 접근이 제한된 사내 경로에서 보관하고, GitHub Release에서는 패키징·업데이트 도구를 받습니다. 대상 사이트에서 적용할 때는 사이트에 맞는 `--release diplo` 또는 `--release europa`를 사용합니다. [적용 및 Cockpit 재구성](docs/SITE-PORT-PREFLIGHT.md)
