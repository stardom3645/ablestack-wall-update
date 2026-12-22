# Diplo 제품 기본값과 Grafana 기본 객체 패키징

패키저는 승인된 Diplo CCVM 템플릿 또는 그 읽기 전용 복제본을 읽습니다. `wall-defaults`와 `wall-content`를 선택하면 제품 설정·서비스 정의와 기본 객체를 기존 실행 파일 번들에 추가합니다. 적용 도구는 이 단계에 포함되지 않습니다.

이 문서의 객체 JSON 및 병합용 설정은 개별 검토 프로필에 해당합니다. Cockpit 재구성과 Grafana 제품 DB 전체 교체의 주 경로는 [wall-reconfigure](PACKAGING.md#전체-db-교체와-cockpit-재구성용-번들)입니다.

## 템플릿 파일과 검토 기준

`package-wall.sh inspect-defaults --root /`는 존재하는 허용 후보의 원본 절대 경로·SHA-256·정책을 출력합니다. 파일 본문은 출력하지 않습니다. Prometheus의 실제 `rule_files`도 읽으며, YAML 확인에 필요한 PyYAML을 사용할 수 없으면 Rule 조회 상태를 `unavailable`로 표시합니다. 검토할 기본 설정이나 Rule이 YAML이면 Python 환경에 PyYAML이 필요합니다. 최신 Git 사본을 대체 원본으로 사용하지 않습니다.

로컬 승인 JSON의 `files`는 **검토한 원본 절대 경로 → SHA-256** 매핑입니다. 아래 값은 형식 예시입니다. 실제 조회값을 사용하며 승인 JSON과 출력 번들은 Git 밖에 둡니다.

```json
{
  "files": {
    "/usr/share/ablestack/ablestack-wall/grafana/conf/defaults.ini": "<template-sha256>",
    "/usr/share/ablestack/ablestack-wall/python/wall_release.py": "<template-sha256>",
    "/etc/systemd/system/grafana-server.service": "<template-sha256>"
  },
  "prometheus_jobs": [],
  "required_plugins": []
}
```

| 템플릿 후보 | 패키징 및 적용 정책 |
| --- | --- |
| `W/python/{config_wall,config_loki,config_netdive,wall_release,start_services,host_ping_test}.py` 및 허용 목록의 초기 인증·알림 스크립트 | 승인되고 자격증명 검사를 통과한 소스만 `payload/defaults/`에 수록합니다. Python import와 선택 소스에서 확인된 `PyYAML`, `sh`, `PyMySQL`, `requests`, ABLESTACK 시스템 모듈 의존성은 manifest에 기록합니다. `wall_release`를 import하는 경우 같은 템플릿의 동반 파일을 요구합니다. 초기 구성 스크립트는 검토용이며 적용기가 자동 실행할 대상에서 제외합니다. `initDB()`를 호출할 수 있는 `config_wall.py config`와 운영 재구성 명령을 이 패키저는 호출하지 않습니다. 비교한 monitor의 `config_wall.py` 사본은 자격증명·사이트 값 검사에서 차단됐습니다. 실제 템플릿에도 값이 들어 있다면 제거된 제품 관리본으로 템플릿을 정비하고 다시 승인할 때까지 해당 파일은 보류합니다. 템플릿에 실제로 있는 승인 wheel은 `python_wheels`에 절대 경로와 SHA-256을 지정해 추가할 수 있습니다. 배포판 이름·버전·의존성 정보를 기록하고 `payload/defaults/dependencies/python/`에 보관합니다. 설치는 수행하지 않습니다. 운영체제의 ABLESTACK 모듈과 미확인 wheel은 호환성 확인 항목입니다. |
| `W/prometheus/prometheus.yml` | `prometheus_jobs`로 실제 원본에서 검토한 제품 job을 선택합니다. 전송·수집 대상 정의, 인증, 외부 라벨, 현장 지표 전달과 Federation을 제외한 병합용 설정을 생성합니다. 기존 사이트 target, job, 인증, remote-write, Federation은 보존 대상입니다. |
| `W/prometheus/` 아래 해당 YAML의 `rule_files`가 실제로 참조하는 제품 Rule | 승인된 Rule 파일을 함께 묶습니다. `prometheus.yml` 해시와 참조 패턴을 대조합니다. 기존 Rule을 통째로 교체하거나 새 활성 Rule 목록을 강제하지 않습니다. 이전 Diplo 조회에서는 `rule_files: null`이 관찰되어 포함이 확정된 제품 Rule이 없었습니다. |
| `W/loki/loki-local-config.yaml`, `W/{process-exporter/process.yml,blackbox-exporter/blackbox.yml}`, `N/netdive.yml` | 승인한 원본을 병합용으로 수록합니다. 기존 Loki 저장 경로·schema·tenant, process 및 probe 현장 옵션, Netdive endpoint·TLS/auth·상태 경로가 우선입니다. `W/process-exporter/scvm_process.yml`은 SCVM용 참고 설정이며 CCVM 프로필에서 원격 적용하지 않습니다. Promtail 역할별 입력은 기존 `wall-collector`의 대상이고 현장 생성 YAML·position은 보존 대상입니다. |
| `W/grafana/conf/defaults.ini` 및 명시적으로 검토한 `conf/provisioning/` 리소스 | Grafana 소스와 대조한 상단 전역 키 형식을 지원합니다. `defaults.ini`는 자격증명과 DB 접속 값 등 보호 키를 생략한 병합용 투영을 수록합니다. 새 Grafana 실행 파일과 `wall-defaults`를 함께 선택할 때 이 파일이 필수입니다. 현장 `custom.ini`, DS 자격증명·프로비저닝·권한을 보존합니다. 선택된 템플릿 provisioning 파일은 적용 전에 리소스별 소유권을 확인할 자료입니다. 파일을 그대로 설치해 Grafana가 자동으로 프로비저닝하게 하는 동작은 없습니다. |
| `W/grafana/data/plugins/yesoreyeram-infinity-datasource/` | 같은 템플릿에서 찾아 승인한 Infinity 배포 트리만 수록합니다. `plugin.json`의 ID·버전·Grafana 의존성, `module.js` 및 backend 선언 시 Linux amd64 실행 파일, 검토 목록과 소스 파일 목록의 일치를 검사합니다. Grafana 서명 manifest의 존재 여부는 기록하며 서명 자체와 새 런타임에서의 로딩은 별도 검증 항목입니다. 배포 위치 자체는 고정 후보이며 템플릿에서 찾아지지 않을 경우 다른 디렉터리나 Git 자산을 추정해서 묶지 않습니다. |
| `/etc/systemd/system/<Wall 서비스>.service`, 같은 서비스의 승인한 `.service.d/*.conf`, `/etc/sysconfig/grafana-server` | 제품 정의를 검토·병합할 자료로 수록합니다. 현장 env 값, enabled 상태, 서비스 계정·권한과 사이트 drop-in은 보존합니다. `EnvironmentFile` 참조가 있더라도 해당 파일을 따라가서 복사하지 않습니다. 토큰·비밀번호가 들어 있는 유닛과 env는 차단합니다. Mold의 `wall.env`·drop-in, 인증서, 런타임 DB와 스토리지 볼륨은 범위 밖입니다. |

`W`는 `/usr/share/ablestack/ablestack-wall`, `N`은 `/usr/share/ablestack/ablestack-netdive`입니다. 매니페스트가 제품 기본 파일의 원본 절대 경로, 원본 SHA-256, 결과 SHA-256, 병합·교체·검토 정책을 각각 기록합니다. 반환되는 archive 경로는 `payload/defaults/<템플릿 상대 경로>`입니다. 변환한 입력도 원본을 변경하지 않습니다.

## Grafana 기본 콘텐츠 승인과 추출

`wall-content --seed-plan <local-json>`은 템플릿의 `W/grafana/data/grafana_org.db` 또는 `grafana_gfs.db` 중 지정한 seed를 읽습니다. 조직·UID를 승인 목록으로 지정하고 원본 SHA-256, SQLite sidecar 부재, `quick_check`를 검사합니다. 운용 중인 `grafana.db`, DB 자체, 이력, 토큰, 알림 수신 설정·contact point는 번들로 들어가지 않습니다.

```json
{
  "org": {
    "sha256": "<template-seed-sha256>",
    "org_id": 1,
    "dashboards": ["<approved-dashboard-uid>"],
    "alerts": ["<approved-alert-uid>"]
  }
}
```

`gfs`도 같은 계약으로 독립 지정할 수 있습니다. 성공한 객체는 `payload/content/{org,gfs}/{dashboards,alerts}/<uid>.json`에 수록됩니다. 대시보드가 저장한 동적 변수의 현재 값과 옵션, DB 내부 ID와 버전은 제외합니다. 경보는 폴더 UID·그룹·쿼리·정지 상태·패널 연계를 남기고 평가 간격을 manifest에 기록합니다. 현장에서 고객이 편집한 UID, 그룹·평가 간격 및 notification 경로의 충돌 판단은 적용 단계의 몫입니다.

seed에 고정 주소가 있는 객체는 자동으로 건너뛰거나 값을 추측하지 않습니다. 필요하면 같은 variant의 `portable_strings`에 `{"dashboards":{"<uid>":[{"path":["dashboard","links",0,"url"],"before_sha256":"<old-string-sha256>","value":"<reviewed-portable-url>"}]}}`를 추가합니다. 쿼리·링크 등 허용 위치의 문자열 하나와 원본 문자열 해시를 맞춘 뒤 검토된 값만 적용합니다. 문자열 외 값이나 리소스 UID·폴더·연결 패널은 수정할 수 없습니다. 변환 후에도 내부 주소·자격증명 검사를 적용합니다.

seed의 대상 조직이 Infinity 데이터소스를 사용하는 경우 의존성을 manifest에 기록합니다. 제품 기본 설정과 seed를 같이 패키징할 때 해당 플러그인의 승인된 배포 트리가 필요합니다. `--content-dir`은 기존에 검토 완료한 JSON 입력 방식입니다.

## 전체 프로필로 검토하는 예

```bash
umask 077
work=$(mktemp -d /var/tmp/wall-approved.XXXXXX)
./packaging/package-wall.sh inspect-defaults --root / > "$work/defaults.inventory.json"

# 검토한 defaults-plan.json과 seed-plan.json을 같은 로컬 디렉터리에 준비
profiles=(--profile wall-grafana --profile wall-collector --profile ccvm-exporters
          --profile netdive --profile wall-defaults --profile wall-content)
options=(--root / --template-id diplo-approved --probe-versions
         --defaults-plan "$work/defaults-plan.json" --seed-plan "$work/seed-plan.json")
./packaging/package-wall.sh preflight "${profiles[@]}" "${options[@]}" > "$work/preflight.inventory.json" &&
bundle=$(./packaging/package-wall.sh build "${profiles[@]}" "${options[@]}" \
  --inventory "$work/preflight.inventory.json" --output-dir "$work") &&
./packaging/package-wall.sh verify "$bundle"
```

## Cube·SCVM과 Netdive Agent 호환성

| 영역 | 소스에서 확인한 범위와 판단 기준 |
| --- | --- |
| Cube 수집기 | monitor 비교본의 `python/config_wall.py`가 Cube에서 node·process·libvirt·license 서비스를 다룹니다. 템플릿의 IPMI job 및 스크립트 참조는 Cube 설치 여부와 별개입니다. 기존 Cube가 현재 Wall의 `job/instance`, metric 이름·labels·프로세스 그룹을 공급하면 CCVM의 변경만으로 Cube 바이너리를 같이 바꿀 근거가 없습니다. 실제 현장 port·ABI·노드/프로세스/VM·IPMI·라이선스 지표를 대조하고 누락된 exporter만 별도 계획으로 검토합니다. |
| SCVM 수집기 | monitor에 `scvm`, `scvm-process-exporter`, `scvm-blackbox` 경로와 Standalone 분기가 있습니다. 역할별 process/Promtail 설정과 Glue/Federation을 구분합니다. SCVM 실효 unit·metric·로그 push를 확인한 뒤 영향을 받는 수집기만 별도 갱신 대상으로 판단합니다. 현재 CCVM 번들에 SCVM 바이너리나 서비스 적용 단계는 없습니다. |
| Netdive Agent | 콘솔 빌드 기준 `3dbeb21e`와 비교 브랜치 `1e32ebfb` 모두 Analyzer와 Agent에서 `/ws/agent/topology`를 사용합니다. 공통 경로만으로 버전 혼용을 확정할 수 없으므로 실제 Agent의 빌드·아키텍처·`analyzers` 주소·TLS 인증을 보존한 복제본에서 연결, 초기 topology sync, probe, 재접속을 시험합니다. Analyzer 업그레이드 후 기존 Agent가 이 계약을 충족하면 Agent 교체는 필요하지 않습니다. Agent와 Cube/SCVM의 바이너리는 해당 역할의 원본에서 별도로 검증해야 합니다. |

과거 템플릿 조회로 확인된 서비스 경로와 버전을 기준으로 후보를 정했습니다. 이번 템플릿 SSH 연결은 시간 초과됐습니다. 현재 템플릿의 실제 디렉터리와 Infinity 설치, 추가 Rule 및 Agent 혼용 동작은 실측이 남아 있습니다. 비교한 Grafana 소스의 기본 설정, monitor의 org/gfs seed 및 로컬 fixture 검증은 템플릿 실측과 구분합니다.
