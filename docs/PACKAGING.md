# Diplo·Europa CCVM에서 Wall 패키징

승인된 릴리즈의 CCVM 템플릿에서 실행합니다. 준비된 설치 파일과 파일 소유권을 읽어 번들을 만들고, 서비스 상태·유닛·설정·데이터는 그대로 유지합니다. Bash, Python 3.9 이상과 출력 공간이 필요합니다. 기본 실행 파일 프로필은 추가 Python 패키지 없이 동작합니다. 제품 기본 YAML·Rule 프로필은 PyYAML이 필요합니다.

`preflight`와 `build`에는 같은 `--release`를 지정합니다. 기본값 `diplo`는 기존 `diplo-ccvm` 매니페스트와 호환됩니다. `--release europa`는 `europa-ccvm` 매니페스트를 생성합니다. Europa에서 `promtail-{ccvm,cube,scvm}-config.yaml` 원본이 없고 `promtail-config-{ccvm,cube,scvm}.yaml`이 있는 경우에는 후자의 원본 경로와 해시를 기록하고, 설치 경로는 기존 구성 스크립트가 읽는 이름을 사용합니다. 다른 레이아웃을 확인하면 허용 목록을 검토합니다.

## 템플릿에서 실행

저장소의 스크립트를 템플릿에 가져온 뒤 저장소 루트에서 실행합니다. 작업 디렉터리는 운영 파일과 Git 체크아웃 밖에 만듭니다. 설치 파일을 읽을 권한이 있는 계정으로 실행합니다.

```bash
umask 077
wall_package_workdir=$(mktemp -d /var/tmp/wall-package.XXXXXX)

./packaging/package-wall.sh preflight \
  --root / --template-id diplo-approved --probe-versions \
  > "$wall_package_workdir/preflight.inventory.json" &&
bundle_path=$(./packaging/package-wall.sh build \
  --root / --template-id diplo-approved --probe-versions \
  --inventory "$wall_package_workdir/preflight.inventory.json" \
  --output-dir "$wall_package_workdir") &&
./packaging/package-wall.sh verify "$bundle_path"
```

`--template-id`는 내부 주소 대신 스냅샷 관리용 라벨을 받습니다. `--probe-versions`는 Linux 템플릿의 `--root /`에서만 사용합니다. `systemctl show`로 유닛의 실효 `ExecStart` 경로를 확인한 뒤 일치하는 바이너리의 `--version` 또는 `version`을 실행합니다. 유닛이 설치되어 있으면 모니터링 서비스가 정지된 템플릿에서도 사용할 수 있습니다. 다른 OS·스냅샷의 `--root PATH`에서는 실행하지 않고 버전을 `unprobed`로 기록합니다. 기본 프로필을 모두 적용하는 대신 필요한 `--profile`만 양쪽 명령에 동일하게 반복 지정할 수 있습니다.

## 전체 DB 교체와 Cockpit 재구성용 번들

기존 사이트를 업데이트할 때는 `wall-reconfigure` 프로필을 단독 선택합니다. 기존 4개 실행 파일 프로필과 승인된 원본 설정·Python·서비스 파일, `grafana_org.db`와 `grafana_gfs.db`를 포함합니다. 제품 DB 두 개의 원본 바이트를 보존합니다. 기존 운영 `grafana.db`와 현장 인증서·키·데이터·env는 수집 대상에서 제외합니다.

공통 번들은 Europa CCVM 템플릿에서 `--release europa --profile wall-reconfigure --common-seed-dir PATH --reconfigure-plan PLAN`으로 생성합니다. `PATH`의 `grafana_org.db`와 `grafana_gfs.db`를 승인 해시로 확인하고, 번들에는 Europa 원본과 Diplo·Europa 적용 대상이 기록됩니다. 적용 시 `--release`는 대상 CCVM의 릴리즈이며 `/etc/os-release`와 대조합니다. 기존 Cockpit 명령을 실행하면 `initDB()` 뒤에 Diplo는 `admin`, Europa는 `ablestack`으로 초기 관리자 로그인 이름을 맞춥니다. 비밀번호, 사용자 ID, 권한과 토큰은 공통 DB에 저장된 값을 사용합니다. 포트와 프로토콜은 대상 CCVM에서 캡처한 값을 사용합니다.

### 공통 번들 템플릿 표준 경로

경로는 `/usr/share/ablestack/ablestack-wall/` 기준입니다. 도구가 설치된 제품 DB와 TLS 파일을 직접 읽습니다. 제품 DB나 인증서를 따로 복사해 둘 필요가 없습니다.

```text
grafana/data/grafana_org.db
grafana/data/grafana_gfs.db
grafana/tls/rootCA.crt
grafana/tls/wall.crt
grafana/tls/wall.key
tools/wall-package/reconfigure-plan.json
```

승인 목록은 템플릿 제품 파일을 변경할 때 검토해 갱신합니다. 패키징 담당자는 Wall 설치 디렉터리에서 `./tools/wall-package/packaging/build-common-wall.sh`를 실행하면 됩니다. `tools/wall-package`에는 GitHub의 도구와 승인 목록만 관리합니다. 별도 승인 목록이나 출력 경로를 지정할 때는 `./tools/wall-package/packaging/build-common-wall.sh APPROVAL_DIR OUTPUT_DIR`를 사용합니다. 이전 방식으로 별도 승인 DB나 인증서 경로를 써야 하는 경우 `package-wall.sh`의 기존 옵션을 사용할 수 있습니다.

기존 릴리즈별 번들과 `prepare-diplo-seeds` 명령은 이전 작업과 호환됩니다. 공통 번들을 만들 때는 Diplo용 제품 DB를 별도로 생성할 필요가 없습니다.

HCI 제품 DB의 종합 대시보드와 클러스터 상태 보고서에서 시스템 VM 집계를 갱신하려면 `package-wall.sh prepare-system-vm-seeds --org-db PATH --gfs-db PATH --output-dir NEW_DIR`로 승인된 오프라인 DB의 새 사본을 만듭니다. 두 패널 모두 CCVM과 SCVM의 Prometheus `up`을 사용합니다. 전체는 수집 대상 수, 실행은 정상 스크레이프 수, 정지는 수집 대상에서 정상 스크레이프를 뺀 값입니다. 제품 DB 새 사본의 해시를 `--reconfigure-plan`에 승인한 뒤 `--common-seed-dir NEW_DIR`로 재패키징합니다. GFS 제품 DB와 기존 인증 데이터는 원본 그대로 유지합니다.

Europa 공통 번들에서 별도로 검토한 Wall 서버 인증서와 키를 사용할 때는 `--serving-tls-dir PATH`를 사용합니다. 승인 계획의 `wall.crt`와 `wall.key` 해시는 이 디렉터리의 파일에 해당합니다. 패키징 시 Europa 템플릿의 Root CA로 서명 체인과 `ccvm` DNS SAN을 검증합니다. 적용에는 이 번들을 지원하는 `update/update-wall.sh`를 사용합니다. 재구성하면 번들 코드가 Infinity와 Reporter의 Wall 내부 주소를 `ccvm`으로 바꾸고 사이트의 포트와 프로토콜을 사용합니다. 구성된 서버 인증서가 Root CA로 검증되면 `ccvm`만 참조하는 제품 설정의 TLS 검증을 켭니다. 현장에서 발급한 토큰과 `api.key`, CA 개인 키는 패키징 대상에서 제외합니다.

템플릿 `grafana/tls`의 `rootCA.crt`, `wall.crt`, `wall.key`, `wall.cnf`, `wall.csr`는 파일별 SHA-256을 승인한 뒤 비공개 재구성 번들에 넣습니다. `rootCA.crt`는 공개 CA 인증서입니다. 서버 인증서와 키를 포함할 때는 쌍과 인증서 체인을 함께 검증하고 번들 안의 `wall.key` 권한은 `0600`으로 제한합니다. 적용 도구는 누락된 경로만 추가하고 기존 인증서, 키와 HTTP/HTTPS 설정을 보존합니다. 재구성 코드에 `rootCA.crt`가 필요한 경우 현장이나 번들 중 한 곳에 있어야 서비스 정지 단계로 넘어갑니다.

템플릿에 `python/site_ports.py`가 있으면 승인 계획에 `python/config_wall.py`와 `python/site_ports.py`의 절대 경로와 SHA-256을 함께 지정합니다. 새 번들은 두 파일을 템플릿과 같은 바이트로 담으며, 적용 도구는 번들에 들어 있는 두 파일을 그대로 설치합니다. 원본 코드에 저장된 비밀번호나 수집 데이터 삭제 구문이 있으면 사전 점검이 중단됩니다. 구형 번들의 스테이징 패치와 기존 Mold 인증 참조 처리 방식은 유지합니다.

새 번들의 `config_wall.py`가 Netdive의 `mold.db.passwordFile`을 사용할 경우, 절대 경로의 비어 있지 않은 파일을 서비스 정지 전에 확인합니다. 구형 Diplo에서 파일 참조가 없으면 기존 사이트의 Netdive 또는 Wall에서 확인한 자격증명을 권한 `0600`으로 저장하고 참조를 추가합니다. 이 변경은 백업·복구에 포함하며 자격증명은 전송 패키지에 포함하지 않습니다. Grafana `defaults.ini`에 보호해야 할 설정이 있는 경우 검토용 사본에서 해당 항목을 제거하고, 매니페스트에 원본과 배포 사본의 해시를 기록합니다.

`--reconfigure-plan`은 아래 구조의 템플릿별 승인 JSON입니다. 실행 파일은 기존 프로필의 설치 경로를 읽으며, `defaults.files`는 `inspect-defaults`가 보고한 절대 경로와 SHA-256을 검토해서 작성합니다. Grafana seed 해시는 템플릿의 두 제품 DB 실파일에서 별도로 확인합니다. 현재 루트에서 감지한 실행 파일 이외에 Prometheus/Loki/Grafana 및 해당 Exporter/Netdive 설정, Grafana sysconfig, 주요 구성 스크립트와 CCVM 제품 유닛은 필수입니다. 기존 구성에서 실제 참조하는 제품 Rule, 역할별 동반 스크립트, 플러그인과 wheel은 확인된 원본만 지정합니다.

```json
{
  "defaults": {
    "files": {
      "<approved-template-absolute-path>": "<sha256>"
    },
    "required_plugins": []
  },
  "seeds": {
    "org": "<approved-grafana_org.db-sha256>",
    "gfs": "<approved-grafana_gfs.db-sha256>"
  }
}
```

```bash
umask 077
reconfigure_work=$(mktemp -d /var/tmp/wall-reconfigure.XXXXXX)
./packaging/package-wall.sh inspect-defaults --root / > "$reconfigure_work/defaults.inventory.json"
# Review the actual template inputs and use a local approval plan.
approval=/path/to/reconfigure-plan.json
args=(--root / --template-id diplo-approved --probe-versions --profile wall-reconfigure
      --reconfigure-plan "$approval")
./packaging/package-wall.sh preflight "${args[@]}" > "$reconfigure_work/preflight.inventory.json" &&
bundle=$(./packaging/package-wall.sh build "${args[@]}" \
  --inventory "$reconfigure_work/preflight.inventory.json" --output-dir "$reconfigure_work") &&
./packaging/package-wall.sh verify "$bundle"
```

제품 실행 파일은 `payload/usr/…`에, 재구성 원본과 두 seed는 `payload/reconfigure/…`에 수록합니다. 대상 CCVM에서 원본 seed 파일을 준비한 뒤 Cockpit의 기존 `config_wall.py config`가 `initDB()`로 사이트 유형에 맞는 DB를 활성화하는 방식입니다. 번들은 자동 설치, DB 쓰기, 파일 제거 또는 서비스 재기동을 수행하지 않습니다.

사이트 포트를 유지하는 업데이트에서는 대상 CCVM의 `properties/`와 그 안의 포트 프로필을 보존합니다. 템플릿의 두 Python 파일을 포함한 번들은 적용 중 파일을 수정하지 않습니다. 구형 번들은 적용 스테이징에서만 호환 패치를 적용하며, 번들에 포트 처리 파일이 없을 경우 도구의 호환 파일을 사용합니다. [사전 점검과 CCVM 구성 연결](SITE-PORT-PREFLIGHT.md)

기존 인증이 포함된 **제품 템플릿 원본**을 그대로 사용하려면 승인 JSON 최상위에 `"retain_template_auth": true`를 추가합니다. `seeds`에서 승인한 `org`와 `gfs` SHA-256과 일치하는 원본에만 적용됩니다. 해당 DB의 인증·연락처 상태와 미사용 페이지를 그대로 보존하므로, 생성한 번들은 템플릿 인증 정보가 든 배포 자료로 관리합니다. 운영 `grafana.db`는 이 승인 대상에 포함되지 않습니다. 옵션 생략 시 인증 상태를 제한하는 기존 정책이 유지됩니다.

두 정책 모두 SQLite 무결성, sidecar, 스키마, 승인 해시 및 필요한 플러그인을 검사합니다. 플러그인에 Grafana 버전 제약이 있으면 `--probe-versions`로 실제 바이너리 버전을 기록합니다. Diplo와 Europa에서 확인한 NFS 정리 구문은 원본 번들에 보존하고 적용 스테이징에서 제거합니다. 다른 재귀 삭제 구문은 검사에서 차단합니다. [현장 적용 및 롤백 설계](DIPLO_WALL_UPDATE_DESIGN.md)

## 개별 검토용 프로필

아래 프로필은 개별 파일 검토와 독립 생성에 사용할 수 있습니다. 전체 DB 교체 절차는 위의 재구성용 프로필을 사용합니다.

| 프로필 | 포함 항목 |
| --- | --- |
| `wall-grafana` | 템플릿의 Grafana 서버, 설치된 보조 CLI·라이선스, `public/` 정적 자산. `assets-manifest.json`의 앱 JS와 전체 entrypoint 참조 파일이 번들에 있는지 검사합니다. 현장 Mold 버전 표기 파일은 제외합니다. |
| `wall-collector` | Prometheus 및 promtool, 설치된 consoles/console libraries, Loki 및 설치된 logcli, Promtail 및 `promtail-{ccvm,cube,scvm}-config.yaml`. 이 프로필은 실행 파일과 입력 템플릿을 담습니다. |
| `ccvm-exporters` | 템플릿의 node, process, blackbox exporter 및 확인된 라이선스. 활성 exporter 설정과 유닛은 패키지에 넣지 않습니다. |
| `netdive` | CCVM Analyzer의 `/usr/share/ablestack/ablestack-netdive/ablestack-netdive`와 그 빌드에 내장된 UI. Agent 및 백업 바이너리, Analyzer 설정, 키와 DB는 제외합니다. |
| `wall-defaults` | 승인된 템플릿 Python·기본 설정·Rule·유닛·필수 플러그인. `--defaults-plan`으로 원본 파일과 SHA-256을 지정합니다. |
| `wall-content` | `--seed-plan`으로 승인 UID를 템플릿 seed에서 읽거나 `--content-dir`의 기존 검토 JSON을 수록합니다. 번들에는 JSON만 들어갑니다. |

`--content-dir PATH` 아래에는 `org/dashboards/<uid>.json`, `org/alerts/<uid>.json`, `gfs/dashboards/<uid>.json`, `gfs/alerts/<uid>.json` 형식으로 승인된 export만 둡니다. 같은 템플릿의 격리 Grafana에서 추출하고, 대시보드는 `uid/panels` 모델 또는 `dashboard`로 감싼 모델, 경보는 `uid/data`가 있는 Provisioning API 형식을 사용합니다. 파일명 UID와 JSON UID가 일치해야 합니다. 쿼리·링크·변수에 내부 주소와 자격증명이 있는지 검토한 후 입력합니다.

승인하지 않은 `/etc` 설정과 현장 env, 운영 DB·WAL·로그·작업 볼륨, site secret·TLS, `wall.env`, 고객 플러그인, `/nfs` 및 레지스트리 저장소는 포함하지 않습니다. Cube/SCVM 전용 바이너리와 RPM/OCI 내보내기는 별도 범위입니다. 대상 CCVM에는 [설치와 교체 실패 복구 도구](SITE-PORT-PREFLIGHT.md)를 사용합니다. [제품 기본값과 Grafana seed 사용법](PRODUCT-DEFAULTS.md)

## 출력과 검증

`build`는 새 `<release>-wall-<UTC>-<ID>/`에 다음 파일을 생성합니다. `<release>`는 `diplo` 또는 `europa`입니다.

- `manifest.json` — 프로필, 템플릿 라벨, 구성 요소별 버전과 확인 방식, 원본 기준 상대경로, 파일 크기, 숫자 UID/GID, Unix 모드, Linux 실행 파일 아키텍처, 파일 SHA-256을 기록합니다.
- `wall-payload.tar.gz` — `manifest.json`과 `payload/` 아래 승인된 파일을 담습니다. `payload/usr/...`은 템플릿의 설치 경로를 나타내며 `payload/content/...`은 검토된 JSON 리소스입니다.
- `SHA256SUMS` — manifest와 압축 파일의 SHA-256입니다. 출처 확인에는 신뢰할 수 있는 배포 경로에서 받은 체크섬을 사용합니다. 자체 체크섬 검사는 전자서명이 제공하는 발행자 인증과 다릅니다.

`refresh-and-build.sh`와 `build-common-wall.sh`는 위 파일과 적용에 필요한 `update/`, `packaging/lib/`를 하나의 `europa-wall-….tar`에 담습니다. 대상 CCVM에서 tar를 풀면 번들 폴더가 생성됩니다. 해당 폴더로 이동한 뒤 `./update/update-wall.sh apply .`를 실행합니다. 압축된 `wall-payload.tar.gz`는 다시 압축하지 않으며 생성 중에는 전송 파일과 내부 번들을 위한 임시 공간이 필요합니다.

빌드는 필수 경로, 실행 파일 형식과 읽기 권한, 사전 점검 이후 파일 변경, 저장 공간, 임시 결과물을 검사합니다. 실패한 빌드는 최종 출력 디렉터리를 게시하지 않습니다. `verify`는 아카이브를 파일시스템에 풀지 않고 manifest, 전체 해시, 각 파일의 해시·모드·소유자와 파일 목록을 비교합니다. 파일 capability, SELinux 라벨과 현장 유닛은 후속 업데이트 도구에서 별도로 검증할 항목입니다.

```bash
python3 -B -m unittest discover -s tests -v
```
