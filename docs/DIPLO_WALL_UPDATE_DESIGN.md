# ABLESTACK Diplo Wall 독립 업데이트 및 패키징 설계

2026-12-16 KST · 설계 검토용 · Diplo CCVM `10.10.254.49`

## 결론

**패키징 원본은 Diplo CCVM 템플릿 `10.10.254.49`의 실파일이다.** 실행 파일·빌드 자산·설정 템플릿·기본 대시보드·기본 경보는 정해진 템플릿 스냅샷에서 선별한다. Git은 구현 추적과 호환성 비교에 사용한다. **적용 시에는 기존 사이트의 설정·포트·데이터가 우선이다.** 사이트에서는 기존 설정을 먼저 읽어 적용 계획을 확정한다. Grafana 기본 대시보드와 기본 경보는 UID 단위로 비교해서 API로 갱신한다. Cube·SCVM 수집기와 Netdive는 호환성이 확인된 구성만 별도 단계로 적용한다.

템플릿에서 확인한 설정은 Wall HTTPS `8081`, Prometheus `3001`, Loki HTTP `3100`, Netdive Analyzer 바인드 `8082`다. 모니터링 서비스와 Mold가 중지된 템플릿이라 이 값은 설정 파일과 유닛에서 확인했다. 당시 리스너로 확인된 제품 관련 포트는 Podman 로컬 레지스트리 `15000`이다. 실제 운영 사이트의 포트와 배포 QCOW2/RBD는 별도로 식별한다. `443` 및 `19100–19500` 전환은 역사적 후보 코드로만 비교했고 이 설계의 기본 적용 항목에서 제외했다.

템플릿의 `config_wall.py`, Prometheus YAML, Loki YAML, Grafana 기본 DB 두 개는 조사한 Git 사본과 SHA-256이 다르다. 템플릿에는 `ipmi` scrape job과 `wall_release.py`가 있고 공식 monitor master에는 전자가 없으며 라이선스 수집 job이 포함되어 있다. 패키징에는 템플릿의 실제 파일명·경로·해시를 기록한다. 템플릿과 Git이 다르면 템플릿 파일을 기준으로 잡고 차이를 manifest에 남긴다.

## 1. 현재 구성과 의존성

### 기준 적용 순서

1. **번들 원본**은 `10.10.254.49`의 활성 경로로 지정된 실파일과 그 스냅샷이다. 유닛의 `ExecStart`, 설정 파일과 drop-in이 가리키는 경로를 먼저 확인해 보관본·동명 복사본을 구분한다. 템플릿 런타임이 중지되어 있으면 바인드 설정과 검증된 실파일만 확정값으로 표기한다.
2. **동일 원본의 복제본**은 스냅샷 ID와 체크섬이 확인될 때 사용한다. 배포할 파일·RPM·OCI 이미지의 원본이 확인되지 않으면 해당 프로필을 보류하고 나머지 확인된 프로필을 진행한다.
3. **Git**은 함수·호출자·패키지 스크립트와 버전 차이의 근거로 사용한다. 템플릿 누락 항목은 미확인으로 남긴다. Git에만 있는 파일·job·이미지·포트의 추가는 별도 변경으로 검토한다.
4. **현장 적용**에서는 대상 사이트의 실제 설정과 현재 동작을 먼저 읽는다. 번들의 템플릿 기본값은 신규 리소스 또는 명시적으로 승인된 변경에 적용한다.

| 근거 | 고정 기준과 사용 범위 |
| --- | --- |
| Diplo 템플릿 `10.10.254.49` | `ablestack-template`, Rocky Linux 9.8 x86_64 계열, `ABLESTACK-V4.0-4.0.15-1.el9.x86_64`. Mold RPM `4.21.0.0-Mold.Diplo.202609221440.1`. 인증된 셸에서 경로·유닛·버전·해시를 조회했다. |
| Mold | 공식 `ablecloud-team/ablestack-cloud@ablestack-diplo` `a95ca3f0ef7`. 템플릿에 설치된 9월 빌드와 별개다. |
| Cube 및 템플릿 조립 | 공식 `ablestack-cockpit-plugin@ablestack-diplo` `74fbbc02b3`. Kickstart 공식 HEAD `470c4a3545`는 이미지 조립과 방화벽 소스 확인에 사용했다. |
| Wall 설치·설정 | 공식 `ablestack-monitor@master` `67b173016b`에 원격 Diplo 전용 브랜치가 없어 공통 배포 코드를 확인했다. Diplo 비교에는 `data/diplo`와 `f10a7f8`, 전환 이력 비교에는 `6761911`을 사용했다. `97349a0`와 12월 7일 로컬 설정 사본도 템플릿 실파일과 해시가 다르다. |
| Wall 애플리케이션 | 템플릿 Grafana 바이너리는 `main-2024-hw@8733dc7fa6`의 `11.4.0-pre`다. Wall `diplo-260908@93a8d4f094`는 Footer 등의 별도 비교 기준이다. 비교용 11월 rootfs 아카이브는 체크섬이 일치하지만 frontend build와 Python 일부만 포함한다. |
| Netdive | `skydive@netdive-main` `1e32ebfbd2`와 `skydive-ui@master` `233a2ff08f`, 이전 콘솔 빌드의 `3dbeb21e`/`41125e6`를 확인했다. 최신 Git UI가 현재 템플릿에 포함됐다고 가정하지 않는다. |

CCVM 템플릿을 준비할 때 Cockpit-plugin은 승인된 Diplo 소스를 최신으로 동기화하고, monitor 설치 트리는 수동 관리한다. 패키저는 준비가 끝난 템플릿 안에서 실행하여 설치 파일과 빌드 출처를 기록한다. Git checkout은 유닛·스크립트 호출 경로의 추적 자료로 둔다. Kickstart는 분할 파일을 `/var/lib/libvirt/images/ablestack-template.qcow2`로 합치고 backing overlay인 `ablestack-template-back.qcow2`를 만든다. Cockpit 클러스터 설치는 이 overlay를 `rbd/ccvm`으로 변환할 수 있고 구성에 따라 로컬 이미지 경로도 사용한다. 템플릿 게스트의 현재 구성과 고객이 사용한 이미지 해시는 각각 관리한다. [Kickstart 이미지 조립](https://github.com/ablecloud-team/ablestack-kickstart/blob/470c4a35457069bb3e7d45808d7abf486d86ba02/kickstart/ks/ablestack-ks.cfg#L122) · [Cockpit RBD 생성](https://github.com/ablecloud-team/ablestack-cockpit-plugin/blob/74fbbc02b39b5a6a67889161c3e4fbb560480bd1/python/vm/setup_pcs_cluster.py#L104)

이 문서에서 `W`는 `/usr/share/ablestack/ablestack-wall`, `N`은 `/usr/share/ablestack/ablestack-netdive`다.

```mermaid
flowchart LR
    Exp["Cube · CCVM · SCVM Exporter"] -->|scrape| Prom["Wall Prometheus"]
    BB["CCVM Blackbox"] -->|probe 결과| Prom
    K8s["현장 Kubernetes Prometheus"] -.->|기존 Federation| Prom
    Tail["호스트별 Promtail"] -->|로그 push| Loki["CCVM Loki"]
    Prom --> Grafana["Wall Grafana"]
    Loki --> Grafana
    Glue["Glue Prometheus"] -->|HCI DS| Grafana
    Mold["Mold"] -->|Wall API · Portal| Grafana
    MoldDB["Mold DB"] -->|MySQL DS| Grafana
    Agent["Cube Netdive Agent"] -->|WS topology| Net["Netdive Analyzer · UI"]
    Prom -.->|지원 빌드의 trend API| Net
    MoldDB -.->|현장 연동| Net
```


| 영역 | 템플릿 파일과 버전 | 실행·설정 생성 및 의존성 |
| --- | --- | --- |
| Prometheus | `W/prometheus/{prometheus,promtool,prometheus.yml,consoles/,console_libraries/}`. Prometheus **3.5.1**, revision `7d42ddfa`. | `/etc/systemd/system/prometheus.service`가 `--config.file=W/prometheus/prometheus.yml`, `--storage.tsdb.path=/nfs/prometheus`, `90d`, `60GB`를 사용한다. 데이터 경로 이름만으로 실제 NFS 마운트를 단정하지 않는다. `config_wall.py::configYaml`이 YAML의 job별 static target과 probe relabel을 구성한다. |
| Grafana | `W/grafana/bin/grafana-server`, `public/`, `conf/`, `data/plugins/`, `data/grafana.db`와 `grafana_{org,gfs}.db`가 사용하는 구조. 바이너리 **11.4.0-pre** `8733dc7fa6`. | `grafana-server.service`, 작업 경로 `W/grafana`, `/etc/sysconfig/grafana-server`. `defaults.ini`의 `[server]`와 SQLite 설정을 읽는다. `GF_*`와 유닛 옵션이 현장 경로를 덮을 수 있다. 기존 sysconfig 소스의 provisioning 경로 표기가 `grafanaconf/provisioning`이므로 실제 `cfg:default.paths.provisioning`과 `[paths]`를 함께 확인한다. |
| Loki | `W/loki/{loki,logcli,loki-local-config.yaml}`. Loki **3.4.4** `4108c5d6`. | `loki.service`. `auth_enabled: false`, `/nfs/loki`, filesystem/TSDB v13, retention `90d` 확인. 공식 YAML은 chunks·rules·compactor를 그 아래에 둔다. `ruler.alertmanager_url`의 `localhost:9093`는 수신처 설정이며 Alertmanager 실행을 뜻하지 않는다. |
| 로그 수집 | `W/promtail/promtail` **3.4.4** `4108c5d6`. 실제 입력 파일은 `promtail-{ccvm,cube,scvm}-config.yaml`. | `promtail.service`는 `promtail-local-config.yaml`을 소비한다. `config_loki.py::LokiPromtailConfig`가 호스트별 `HOSTNAME`을 치환하고 원격에서 파일을 덮어쓴 뒤 서비스를 기동한다. 공식 master 입력 파일명 `promtail-config-{ccvm,cube,scvm}.yaml`과 로더 기대 이름이 달라 템플릿의 확인된 이름으로 패키징한다. positions 파일과 로그 경로·파이프라인·라벨은 현장본을 유지한다. |
| CCVM Exporter | `W/node-exporter/node_exporter` **1.9.1**, `W/process-exporter/process-exporter` **0.7.5**, `W/blackbox-exporter/blackbox_exporter` **0.19.0**. | `node-exporter.service`, `process-exporter.service`, `blackbox-exporter.service`. process YAML의 process group과 blackbox YAML의 `icmp`/`tcp_connect`가 쿼리·경보 계약이다. ICMP 권한·capability와 SELinux도 수집기 경로에서 유지한다. |
| Cube·SCVM Exporter | monitor `exporters/{node-exporter,process-exporter,blackbox-exporter,libvirt-exporter,license-exporter}/` 및 `systemds/{host,vm}/`. Cube libvirt·license와 IPMI의 실제 실행 파일·버전은 대상 Cube 확인 필요. | CCVM에서 scrape한다. libvirt exporter는 libvirt 및 설정에 따라 Mold DB에 의존한다. license exporter는 Python과 `license-exporter/config/license-exporter.env` 사용. SCVM은 node/process/log 수집과 Glue Prometheus에 의존한다. CCVM 템플릿에 제품 서비스 파일이 있다는 사실로 Cube의 설치 상태를 판단하지 않는다. |
| Netdive Analyzer·Agent | 템플릿 `N/ablestack-netdive`의 version 출력은 **0.27.0-console-20260528**. `N/netdive.yml`과 `netdive-analyzer.service`가 이 루트의 바이너리 사용. `N/tls/` 아래의 동명 파일은 유닛이 가리키는 경로와 다르다. | Analyzer에 Cube의 `netdive-agent.service`가 `/ws/agent/topology`로 연결한다. Go 바이너리에 UI `/ui_v2/`를 내장하는 빌드가 있다. `netdive-main`은 SQLite 수동 포트 매핑·이벤트·Mold 자격증명과 선택된 topology/flow backend 및 etcd를 사용한다. `N/secrets/`, TLS, SQLite/WAL, etcd, 외부 backend와 Mold DB 연결 정보를 각각 보존한다. |
| Mold·연동 | `/usr/lib/systemd/system/mold.service`, `/etc/default/cloudstack-management`, `/etc/systemd/system/mold.service.d/20-wall-env.conf` → `/usr/share/ablestack/wall.env` 확인. | Mold는 Grafana 경보 API를 호출하고 Portal 링크를 조합한다. Wall은 Mold MySQL과 필요한 경우 Glue·Loki를 데이터소스로 사용한다. `wall_release.py` 참고본은 Mold `/usr/share/cloudstack-management/webapp/config.json`의 `buildVersion`을 Wall `public/ablestack-release.json`에 반영한다. 배포 시 현장 Mold에서 읽은 표시 버전을 유지하거나 같은 helper로 다시 생성한다. |
| 레지스트리·컨테이너 | Podman **5.8.2**. `registry:2`가 `15000→5000/tcp`로 실행. 로컬 레지스트리 태그에 Prometheus, node-exporter, Alertmanager, Loki, Promtail 및 Glue Grafana가 있다. | CCVM의 Wall 서비스는 해당 컨테이너 대신 호스트의 바이너리를 실행하는 구성이다. 이미지의 존재와 소비자를 구분한다. Ceph/Glue·Keycloak 이미지는 Wall 번들 범위에서 제외한다. |

[Prometheus 유닛](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/systemds/vm/prometheus.service#L7) · [Loki 설정](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/loki/loki-local-config.yaml#L1) · [Promtail 생성](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/python/config_loki.py#L89) · [Analyzer와 로컬 DB 시작](https://github.com/stardom3645/skydive/blob/1e32ebfbd2b8816a647b3cacfa7b114ea99815ad/analyzer/server.go#L331)

### 설정 생성 경로

- **최초 구성.** Cockpit `src/features/wall-monitoring-wizard.js:405,428`가 `config_netdive.py config`와 `config_wall.py config`를 호출한다. `config_wall.py:629–674`의 초기화 분기에는 `configTrustStore()`, `initDB()`, `configYaml()`, `configIni()`, `configDS()`, `configSkydiveLink()`, `configMoldUserDashboard()`가 있다. `initDB():518–536`은 HCI/HCI-filesystem용 org 또는 나머지 gfs seed를 현장 `grafana.db`에 강제 복사하고 WAL/SHM 파일도 지운다. 기존 사이트 업데이트에는 이 진입점을 사용하지 않는다. 초기 구성의 `configMoldUserDashboard():459`는 Mold DB 값을 쓰고 `configIni():351`는 `defaults.ini`를 재작성한다. [Cockpit 초기 구성](https://github.com/ablecloud-team/ablestack-cockpit-plugin/blob/74fbbc02b39b5a6a67889161c3e4fbb560480bd1/src/features/wall-monitoring-wizard.js#L405) · [Wall 초기 구성](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/python/config_wall.py#L629)
- **호스트 추가·수집 갱신.** Cockpit `src/features/card-cloud-cluster-status.js:271` → `config_wall.py update`. 템플릿에서는 `configYaml():238` 진입점과 현재 YAML의 `ipmi` job을 확인했다. Git 비교본 `configYaml():230`은 job 이름마다 첫 static group의 targets 전체와 probe relabel 마지막 항목의 `replacement`를 교체한다. Standalone에서 SCVM jobs를 제거하고 `host-license`를 보강하는 동작은 Git 비교본에서 확인했다. 템플릿의 해당 분기는 본문 확인이 필요하다. Git 비교본 `main():681`은 YAML을 먼저 쓴 뒤 원격 SSH로 서비스를 enable/restart하고 Loki/Promtail 설정을 구성한 뒤 promtool 검사와 Prometheus restart를 한다. Netdive 실패는 warning과 code 200을 함께 줄 수 있다. 현재 명령은 업데이트 검증/롤백 경계로 재사용하기 어렵다. `/etc/cluster.json`의 배치 유형과 주소 입력, job 정의, promtool 검사 같은 작은 로직을 재사용한다. [Wall 갱신 분기](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/python/config_wall.py#L681)
- **데이터소스·인증.** `configDS():363–399`는 이름 기준으로 Wall `localhost:3001`, Glue `9095`, Mold `localhost:3306`, Infinity `https://ccvm:8081`를 설정한다. `configGlueDsCron():402`는 `glueDsUpdate`를 5분 간격으로 연결하며 Standalone에서는 제거한다. 이것이 현장 DS 값보다 우선하도록 실행하면 주소와 커스텀 DS 설정이 어긋난다. `create_admin_apikey.py`의 `properties/api.key`와 Mold `wall.api.token`/`WALL_API_TOKEN`은 서로 다른 경로다. Mold는 설정된 토큰으로 `/api/user`를 먼저 확인한 뒤 rules/Ruler/Alertmanager API를 호출한다. `wall.base.url`은 `monitoring.wall.portal.*`와 별개다. 인증서 체인·SAN·Java/OS truststore·Mold 프로세스 재로딩 요구를 별도로 검증한다. 검증은 `TLS handshake → /api/user → rules 읽기 → 승인된 canary에서 rule 변경` 순으로 진행한다. 실패 지점을 구분하고 토큰·TLS 설정을 자동 완화하지 않는다. [Mold API 클라이언트](https://github.com/ablecloud-team/ablestack-cloud/blob/a95ca3f0ef7c40794da7db4903b857ee23da28e7/plugins/integrations/wall-alerts/src/main/java/org/apache/cloudstack/wallAlerts/client/WallApiClientImpl.java#L82) · [Wall DS 및 cron](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/python/config_wall.py#L363)
- **Alert와 Rule.** 템플릿의 Prometheus YAML은 `rule_files: null`이다. 공식 샘플도 같고 `alertmanagers.static_configs.targets: null`이다. Git `wall-template/alert/`는 Grafana JSON 템플릿으로 취급한다. 운영에서 별도 `rule_files`, Alertmanager, Recording Rule, remote-write, Kubernetes `/federate` 설정이 추가되었으면 해당 파일과 실행 인자를 그대로 보존한다. Glue가 제공하는 경보/대시보드 RPM과 registry 이미지도 Wall 기본 경보의 소유권으로 간주하지 않는다.

## 2. 패키징 대상과 실제 배치 경로

아래 경로는 템플릿의 유닛과 실파일에서 확인한 항목을 우선한다. 테이블의 역할별 후보 중 원본이나 소비 경로까지 확인되지 않은 구성은 해당 프로필의 확인 항목으로 남긴다.

| 프로필 | 패키지에 포함하는 경로·항목 | 현장 배치 정책 |
| --- | --- | --- |
| `wall-content` | 템플릿의 `W/grafana/data/grafana_org.db`와 `grafana_gfs.db`에서 승인 UID의 기본 리소스를 추출한다. 같은 빌드의 격리 복제본으로 API JSON을 확정한다. Git `wall-template/{admin,user,alert}/`는 필드 구조와 리소스 이력 비교에 사용한다. datasource 역할, folder UID, 라이브러리 패널 UID, 버전/정규화 fingerprint만 manifest에 기록. | `grafana.db`는 소스 seed라도 번들에 넣지 않는다. 새 객체와 기존 기본 객체만 API upsert. 다른 UID, 폴더 권한과 현장 DS는 현 상태 유지. |
| `wall-grafana` | `W/grafana/bin/grafana-server` 및 빌드에 실제 동봉된 보조 CLI, `W/grafana/public/` 전체 빌드, 코드에 필요한 동일 빌드 resources/라이선스, 호환성이 입증된 제품 플러그인 ZIP. `conf/`는 필요한 신규 키의 diff와 참조용으로 수록. | 실행 파일과 public assets를 빌드 단위로 전환. 현재 `defaults.ini`, `custom.ini`, unit/sysconfig, `data/` 유지. `public/ablestack-release.json`은 현장 생성물로 유지/재생성. 사용자 플러그인과 Infinity 설정/인증은 보존. |
| `wall-collector` | `W/prometheus/{prometheus,promtool,consoles/,console_libraries/}`, `W/loki/{loki,logcli}`, `W/promtail/promtail` 및 세 입력 템플릿과 호환성 자료. YAML 예제와 제품 소유 Rule이 있으면 개별 artifact. | 활성 YAML·rule·storage·scrape·Loki client 옵션은 구조적 diff. 사이트별 endpoint, NFS/볼륨 및 positions 유지. 서비스 단위 선택 적용. |
| `ccvm-exporters` 및 `cube-exporters`/`scvm-exporters` | `W/{node-exporter,process-exporter,blackbox-exporter}/` 중 승인 바이너리와 참조 YAML. Cube는 승인한 Diplo Cube 빌드에서 `W/libvirt-exporter/libvirt-exporter`, `W/license-exporter/license_exporter.py` 및 offline 의존성을 확인한 뒤 별도 제공. SCVM은 해당 이미지에서 `scvm_process.yml`과 실행 유닛을 확인한다. | 유닛과 active config를 자산에서 추출해 검토하고 변경 항목만 패치. 라이선스 env와 libvirt `conf.json`의 DB/라이선스 값은 현장 재사용. Cube의 현재 빌드에서 검증한 뒤 별도 노드 단위 적용. |
| `netdive` | `N/ablestack-netdive`의 Analyzer용 검증 빌드와 해당 빌드에 내장된 UI, 필요한 경우 별도의 승인 Cube Agent용 빌드. 거기에 맞는 unit/config schema와 API·WS 호환성표. | `N/netdive.yml`, auth, `tls/`, `secrets/`, `netdive.db`와 외부 backend 보존. `N/tls/` 아래의 잠재적 백업 바이너리·복제 설정 제외. Analyzer·Agent 혼용 버전 시험을 통과한 범위만 적용. |
| `wall-config-adapter` | `W/python/{config_wall.py,config_loki.py,config_netdive.py,wall_release.py}`에서 계획 생성에 재사용할 개별 entry point와 안전성 패치. `host_ping_test.py` 등 호출자 호환성 확인. `/etc/systemd/system/` 유닛은 role·variant별 참조 diff. | 전체 디렉터리 이식 금지. 기존 파일의 알려진 구조/해시를 확인하고 최소 patch 또는 신규 helper 적용. `config`/`update`의 현재 사이드 이펙트를 독립 업데이트 실행 경로와 분리한다. `config_smtp.py`, `create_admin_apikey.py`, `*_noti_*.py`, `properties/*`는 관련 경로 확인에 사용하고 번들 기동 동작에서 제외한다. |

호스트 파일은 `rpm -qf`로 소유권을 확인한다. 현재 monitor spec은 `/root/ablestack-monitor/*` 전체를 `W`에 복사하고 뒤이어 `%post` 스크립트를 백그라운드 실행한다. 현장 파일 보호가 필요한 첫 버전에는 명시 allowlist의 비실행 아카이브를 기본으로 선택한다. 배포 선행 사양이 RPM을 요구하는 경우 별도 RPM으로 신규 버전 디렉터리에 설치하고, 설정은 별도 adapter가 다룬다. 템플릿의 개별 제품 RPM이 필요한 경우 동일 NEVRA를 승인된 repo/cache에서 확보한 뒤 RPM payload와 템플릿의 설치 파일 해시를 대조한다. 수동 변경 파일은 템플릿 실파일로 별도 채취한다. RPM 본체를 확보하지 못하면 설치 파일 방식으로 지원되는 구성만 패키징한다. [monitor RPM spec](https://github.com/ablecloud-team/ablestack-monitor/blob/67b173016b5e979f3a0b6ada330eefefbeb87925/tools/make-rpms/ablestack-wall.spec#L35)

- **오프라인 바이너리·RPM.** ELF 아키텍처, glibc/공유 라이브러리, Python interpreter/modules(`sh`, PyYAML, PyMySQL, requests 등), `envsubst`, libvirt, SELinux 컨텍스트와 capability를 역할별로 기록한다. EL8과 EL9 대상은 빌드·동적 링크를 각각 시험한다. 필요한 패키지만 서명된 repo와 네이티브 의존 RPM으로 묶고 현재 패키지 관리자 DB·다른 제품 패키지는 유지한다.
- **오프라인 이미지.** 실제 소비가 확인된 Kubernetes/Glue 수집 관련 작업에서만 `podman save`의 OCI archive 또는 multi-arch index를 보존하는 동등한 방법을 사용한다. source registry/repo digest, manifest digest, image ID, architecture, archive SHA-256을 모두 기록한다. 현장 registry namespace에 load/import 후 소비 환경에서 digest를 재검증한다. 태그 `Diplo`만으로 동일 이미지라고 판단하지 않는다. 템플릿의 `15000` 설정과 registry volume은 복제하지 않는다.
  - 템플릿 이미지 ID 조회값은 `prometheus/prometheus:Diplo` `1aa70f93057d`, `prometheus/node-exporter:Diplo` `2d4c41d6dbcf`, `prometheus/alertmanager:Diplo` `9f27df16978d`, `grafana/loki:Diplo` `0ec816ba4b09`, `grafana/promtail:Diplo` `2eea00b75c86`, `glue/glue-grafana:Diplo` `a0ea5e3c46d9`다. 저장소 접두사는 `localhost:15000/`이며, 짧은 image ID는 배포용 digest와 구분한다.
- **항상 제외되는 상태.** `/nfs/prometheus` 전체(WAL/head/blocks), `/nfs/loki` 전체(chunks/index/WAL/cache/compactor/rules 상태), 모든 현장 DB·WAL·SHM, site scraper·Federation·remote-write 설정, CA private key/TLS private key/truststore, `wall.env`와 API 키, `properties/api.key`, `properties/notification.json`에 담긴 현장값, `N/secrets`, LDAP/SMTP/SSO 설정, `/etc/cluster.json`, host mapping, 외부 volume·이미지 registry 데이터. 현장 백업에는 필요한 상태가 포함되므로 root 제한 저장소에 두고 번들과 분리한다.

## 3. 현장 보존과 병합

### Grafana 기본 대시보드와 경보

1. 템플릿에서 org/gfs별 **제품 UID allowlist**를 만든다. 오프라인에서는 seed DB 읽기와 JSON 변환을 검토하고, 중지된 템플릿에서 API export가 필요하면 별도 격리 복제본에서 같은 버전으로 실행한다. 원본 DB는 배포물·업데이트 입력에 포함하지 않는다. `folderUid`, `orgId`, `dashboard.uid`, `alertRule.uid`, group/interval, `dataSourceUid`, `__dashboardUid__`/`__panelId__`, 라이브러리 패널을 연결한다. 숫자 DB ID와 샘플 자격증명은 이식하지 않는다.
2. 제품 이전 기본본(B), 사이트 현재본(S), 번들 새 기본본(T)을 비교한다. S=B인 UID만 T로 자동 갱신한다. 고객 수정과 제품 수정이 겹치지 않음이 검증된 필드는 3-way merge를 허용한다. 이전 기본본이 없거나 같은 UID의 고객 편집과 충돌하면 계획에 건수·UID·필드를 표시하고 보존한다. 삭제는 별도 승인 목록이 있을 때만 다룬다. 패널 ID, 접근 권한, 조직, 폴더 UID, 임베드 경로와 변수 계약은 유지한다. DS는 제품 역할→현장 DS UID로 매핑하고, 현장 URL·`secureJsonData`·CA는 유지한다.
3. Dashboard는 `GET /api/dashboards/uid/:uid`와 `POST /api/dashboards/db`의 현재 version, UID, folderUid를 사용한다. 저장 직전 재조회와 `412` 처리로 동시 편집을 보호한다. `dashboard_version`과 히스토리 JSON을 직접 수정하거나 포트를 일괄 치환하지 않는다.
4. 경보는 해당 Wall 빌드가 지원하는 **Alerting Provisioning API**의 per-UID 조회·생성·갱신으로 좁힌다. 동일 group에 사용자 rule이 있으면 group 전체 PUT을 하지 않는다. provenance, group interval, rule group의 다른 구성원, 임계값·mute·notification binding, paused 상태, contact point·policy·silence는 그대로 비교·보존한다. file-provisioned rule은 해당 승인된 원본 관리 경로에서만 갱신한다. file export 포맷과 HTTP upsert 페이로드를 구분하고 같은 API로 라운드트립이 가능한지 본다. Mold의 Ruler 편집·threshold 경로가 계속 작동하는지 실제 빌드 조합에서 검증한다. 평가 중 상태가 바뀌는 규칙은 리허설에서 상태 전이와 통지 영향을 확인한다.
5. 새 규칙이 같은 UID·조직에서 다시 적용될 경우 정규화 해시가 같으면 호출하지 않는다. 적용 직전 스냅샷과 적용 후 해시를 객체 단위로 기록한다. 롤백은 적용 후 사용자 추가 변경이 없는 객체에 이전 payload를 복원하고 이번 작업에서 만든 UID만 삭제 후보로 처리한다.

[Wall 대시보드 API 소스 문서](https://github.com/stardom3645/ablestack-wall/blob/93a8d4f0941702694af46c54a6d865c21b31b753/docs/sources/developers/http_api/dashboard.md#L36) · [Wall 경보 provisioning 구현](https://github.com/stardom3645/ablestack-wall/blob/93a8d4f0941702694af46c54a6d865c21b31b753/pkg/services/ngalert/api/api_provisioning.go#L316) · [Grafana 경보 API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/alert-rules/)

### Prometheus·Loki·Netdive 설정

- **Prometheus.** owner에 등록된 job의 endpoint·제품 relabel slot만 구조적으로 비교한다. 기존 job이 없을 때 승인된 managed job만 추가한다. 이름이 같고 구조가 다르면 멈추고 보여준다. `rule_files` 검사 경로는 임시 루트에서도 동작하도록 실제 include 파일을 resolve한다. Kubernetes federation의 `metrics_path: /federate`, `honor_labels`, `params.match[]`, token·TLS·namespace 및 외부 라벨, HA job, scrape interval·timeout·remote-write를 보존한다. 로컬 job과 federation metric의 label cardinality와 중복 여부를 검증한다.
- **Loki·Promtail.** 현장 `schema_config.configs`의 모든 기존 기간과 compactor·chunk·index·WAL·retention 경로를 유지한다. shipper/index 방식 변경은 별도 단계로 계획한다. Promtail은 기존 `clients`, TLS/tenant/인증 헤더, positions, journal/files 꼬리 위치, job 라벨 및 스테이지 순서를 보존한다. 같은 로그 파일에 동일 라벨의 수집기 두 개가 동시에 붙지 않도록 한다. 제품 로그 파싱만 수정할 때 입력 예제와 host별 생성 결과를 비교한다. [Loki 저장 스키마](https://grafana.com/docs/loki/latest/operations/storage/schema/) · [Loki 업그레이드](https://grafana.com/docs/loki/latest/setup/upgrade/)
- **Netdive.** 현장 analyzer scheme/address, 수집 probe와 Agent auth/WS, `etcd.data_dir`, persistence backend, DB key 및 Mold API/DB 연결 설정을 보존한다. `netdive-main` 소스에서 `analyzer/server.go:331`이 SQLite를 열고 `netdive/database/migrations.go:24–158`에서 v1~v5를 수행한다. v2는 수동 매핑 테이블을 다시 만들고 v3는 필드를 추가하며 v4/v5는 이벤트·암호화된 Mold 자격증명을 추가한다. 템플릿 바이너리가 이 모든 migration을 포함하는지는 별도 판정한다. Analyzer 업데이트 전에 agent handshake와 topology resync를 입증하고 변경이 필요할 때만 Cube Agent를 뒤따라 적용한다. [Netdive 마이그레이션](https://github.com/stardom3645/skydive/blob/1e32ebfbd2b8816a647b3cacfa7b114ea99815ad/netdive/database/migrations.go#L24)


## 4. 포트 현황과 하드코딩 분석

### 서비스 포트

첫 번째 값 열은 `10.10.254.49`에서 관찰한 설정과 실제 적용 전 추가로 확인할 경로다. 마지막 열의 Git 기본값과 전환 이력은 비교용이다. 현장 listener와 URL은 대상 노드의 실효 설정에서 확정한다.

| 서비스 | 템플릿 확인값과 현장 확인처 | 기존 기본·Git 비교 |
| --- | --- | --- |
| Cube Cockpit Portal TCP | Mold 최신 Diplo `cube.portal.port=9090`과 템플릿 `config_wall.py:37`의 blackbox 목적지가 `9090`. Cube의 현재 `cockpit.socket ListenStream`은 미확인. 다른 포트 운영 사이트는 해당 값을 유지한다. `19100`은 `f10a7f8` 전환 스크립트 값. | HTTPS `9090` |
| Mold HTTP 및 HTTPS TCP | 템플릿 `config_wall.py:38`은 TCP probe를 `8080`으로 가정한다. Mold 자체 listener와 외부 HTTPS URL은 템플릿에서 미기동이라 미확인. `18443` 같은 사이트 값은 유효한 의도된 override로 취급한다. `443`은 전환안. `mold.api.endpoint`와 서비스 연동 URL은 actual scheme/port/path로 읽는다. | `8080` 및 `8443` (Mold `client/conf/server.properties.in:27,40`), 사이트별 별도 ingress 가능 |
| Mold 관리·DB·Exporter TCP | DB `3306`은 템플릿 `config_wall.py:39` 및 Netdive Git `config/config.go:196`. 선택적 Mold Prometheus Exporter는 `prometheus.exporter.enable=false`가 기본이고 포트 `9595`, `/metrics`, source IP 허용 목록을 별도로 사용한다. Wall scrape 구성에서는 Mold 플러그인 재시작·활성화를 요구하지 않는다. | 관리/agent 계열 `8250` (Mold `cloud-setup-management.in:55`), MySQL `3306` |
| Wall Grafana TCP | **템플릿 HTTPS `8081`**. Mold 최신 `wall.base.url=https://ccvm:8081` 및 Portal `https`/`8081`과 일치한다. 사용자 경로에는 prefix가 있을 수 있으므로 `root_url` 및 CORS/iframe·리다이렉트를 함께 읽는다. `19400`은 전환 코드에서 본 값이다. | Wall 소스 `conf/defaults.ini:32,41` HTTP `3000`. 예전 seed의 Infinity plugin setting에도 `3000` 흔적. |
| Wall Prometheus TCP | **템플릿 `0.0.0.0:3001`**. 유닛, `config_wall.py:30`, Wall DS, Netdive 최신 `defaultWallPrometheusURL` 참조. 인터넷/고객망에 admin API를 추가 노출하지 않는다. | `3001` |
| Cube libvirt exporter TCP | 템플릿 `config_wall.py:31` 및 monitor host 유닛 `--web.listen-address=:3002`. Cube 리스닝은 미확인. Prometheus `libvirt`와 Grafana `instance` 셀렉터가 참조. | `3002` |
| Cube/CCVM/SCVM node exporter TCP | **템플릿 CCVM 유닛 `:3003`**. Cube/SCVM은 대상 host 유닛 확인. `cube`/`ccvm`/`scvm` scrape, Grafana 변수·패널, Netdive 호스트 추이 기본값 의존. `9100`은 org seed의 운영 가이드 annotation에서도 발견됐다. 이 DB에서 `9100`을 실제 scrape보다 우선하지 않는다. | `3003` |
| Cube/CCVM/SCVM process exporter TCP | **템플릿 CCVM `-web.listen-address ":3004"`**. `*-process-exporter` jobs와 경보·패널에 포함. process YML group↔`matches` 라벨 의존. | `3004` |
| Blackbox probe 서버 TCP | **템플릿 CCVM `:3005`**. `__address__`가 exporter, `__param_target`/`pingip`가 실제 probe 목적지다. exporter 포트와 목적지 서비스 포트를 별도로 관리한다. | `3005` |
| Cube IPMI·라이선스 exporter TCP | 템플릿 스크립트 `:3006`/`:3007`. 템플릿 YAML에 있는 `ipmi`를 기본 구성 목록에 포함한다. 공식 master의 `host-license`는 Git 비교 항목이다. 현장에 라이선스 job이 있으면 그대로 보존하고, 신규 지원은 Cube 서비스와 `LICENSE_EXPORTER_PORT` 확인 뒤 결정한다. | `3006`, `3007` |
| Glue Prometheus TCP | 템플릿 `config_wall.py:40`, org seed Glue DS. `glueDsUpdate`가 실제 SCVM IP를 다시 선택하는 경로가 있어 HCI 구성만 별도 검증한다. Prometheus Federation 목적지와 혼동하지 않는다. | `9095` |
| Loki HTTP/gRPC 및 Alertmanager TCP | **템플릿 `3100`/`9096`**, Grafana Loki DS와 Promtail push가 `3100` 사용. `9093`은 Ruler의 조건부 목적지이고 현재 동작 중인 Alertmanager는 확인되지 않았다. | `3100`/`9096`, Ruler 참조 `9093` |
| Promtail 상태 HTTP/gRPC | **세 템플릿 파일에서 동일**. `0`은 gRPC 비활성 설정이다. `/tmp/positions.yaml`과 `http://ccvm:3100/loki/api/v1/push` 확인. | `9080`/`0` |
| Netdive Analyzer/Agent TCP | **템플릿 Analyzer `0.0.0.0:8082`**. 템플릿 Agent는 대상 Cube에서 확인. analyzer scheme은 TLS 필드 및 실제 handshake로 결정한다. `19500`은 공식 운영 기준과 분리된 전환값. Grafana link, Agent analyzers, WS/UI URL, health 및 console endpoint를 각각 추적한다. | Analyzer `8082`, Agent Git 기본 loopback `127.0.0.1:8081` |
| Netdive etcd·Topology backend | `etcd.listen`/`servers`/`data_dir` 및 연결 backend별 확인. upstream Netdive 예제에는 client/peer `12379/12380`이 있고 외부 etcd·Elastic은 운영 설정이 우선이다. 데이터 경로 및 실제 접속점 미확인. | 임베디드 etcd 기본 설정은 Go 소스와 기동 옵션에서 결정 |
| Podman registry TCP | **템플릿 호스트 `15000` → 컨테이너 `5000`**. OCI 공급 전용. 기존 사이트에 같은 포트로 배포할 이유가 없다. | 호스트 구성에 따라 다름 |

Kickstart의 `Ablestack.xml:18–20`은 `3000–3005`와 `19100–19500`/`443`의 방화벽 **허용 범위**를 보여 준다. `19200`/`19300`에 어떤 서비스가 배정됐는지는 읽은 코드로 확정할 수 없다. 실제 Zone/인터페이스/CIDR, 정책 상속, nftables, IPv6와 SELinux 포트 유형을 현장에서 수집하고 updater 기본 동작은 현장 방화벽을 그대로 둔다. [Kickstart 방화벽 소스](https://github.com/ablecloud-team/ablestack-kickstart/blob/470c4a35457069bb3e7d45808d7abf486d86ba02/kickstart/scripts/Ablestack.xml#L18) · [Mold 기본 HTTP/HTTPS](https://github.com/ablecloud-team/ablestack-cloud/blob/a95ca3f0ef7c40794da7db4903b857ee23da28e7/client/conf/server.properties.in#L27)

### 포트가 들어가는 코드와 데이터

| 영역 | 실제 코드·위치와 영향 |
| --- | --- |
| Prometheus targets 및 probe | 템플릿 `W/python/config_wall.py:30–40,238`, 공식 `python/config_wall.py:29–39,91–209,230–345`. 함수가 IP에 문자열 포트를 붙이고 `blackbox-tcp`에 Cube Portal·Mold·DB·Exporter 목적지를 합친다. `prometheus.yml:132–231`의 `__param_target`, `pingip`, `__address__`를 각각 확인. `rule_files` null에 별도 제품 Recording Rule은 없었으며 고객 rule 파일은 미열람. |
| Grafana 패널·변수·링크 | 예를 들어 org UID `eec03wg41s35sa`의 `panels[1].targets[0].expr` `instance="$host:3003"`, `panels[3]`의 `:3002`, `panels[11]`의 `:3004`, `panels[2]`의 `pingip=~"$host:9090"`. `aec03x1adsi68f` 변수에는 `label_values(node_uname_info{instance="$scvm:3003", job="scvm"},nodename)`. `fec03giqwtw5cf`의 `links[2].url`은 Netdive `8082`, `panels[1]`은 Mold `8080` 및 DB `3306` probe를 합산한다. `python/config_wall.py::configSkydiveLink`는 문자열로 `:8082`을 찾는다. `data_source.url/json_data`, `plugin_setting.json_data`와 저장 버전도 따로 조회해야 한다. |
| Grafana Alert·Recording Rule | Alert UID `ee4hhpzr97saoe`는 `probe_success{pingip=~".*:9090"}`, `ae4hqr5tqyy9se`는 `.*:8080`, `fe4hi7x00zaioa`는 `instance=~".*:3004"`를 써서 `label_replace`로 호스트를 추출한 뒤 probe와 join한다. join 값은 IPv6와 host alias에도 유의해야 한다. `be4hpzp5as6wwc`의 `9100`은 안내 annotation에 있다. 산출물에는 제품 Rule만 수정 후보로 표기하고 활성 `rule_files`와 Loki ruler는 현장에서 별도 목록을 만든다. |
| Mold Backend | `plugins/integrations/wall-alerts/.../WallConfigKeys.java:13–17`와 `WallApiClientImpl.java:88,140,190,797,2017`에서 Wall URL·Bearer·Ruler·silence·provisioning API 사용. `WallAlertsServiceImpl`에도 토큰 해석 경로 존재. Diplo `server/.../StatsCollector.java:696,1488`와 KVM wrapper는 host/VM 통계를 Mold/Agent API에서 가져온다. 제품 운영 경로로 좁힌 스캔에서 exporter 포트를 붙여 Wall Prometheus를 직접 쿼리하는 Mold 코드는 발견되지 않았다. 별도 Mold Exporter `9595`와 API 통계는 유지한다. |
| Mold Frontend | `ApiServiceConfiguration.java:29–44`는 Portal/URI 및 `cube.portal.port` 제공. `ActionButton.vue:312,433,468`, `RackDiagramTab.vue:3431`은 Cube Portal 설정을 읽는다. `AutoAlertBanner.vue:2112`와 `OobmCubeUrl.vue:57`은 여전히 `:9090` 직접 결합. `UserMenu.vue:235`, `WallLinkUrl.vue:54`, `IFrameWall.vue:47`는 Wall Portal 설정 소비. 이 URL 경로와 Wall API 주소 설정은 각각 검증한다. |
| Netdive Trend | 최신 소스 `api/server/wall_host_trend_api.go:22,94–110,480,608–642`에서 Prometheus URL `http://ccvm:3001`, `job=cube`, `port=3003`과 `prometheusInstanceCandidates`의 `host+":"+port` 사용. optional `WALL_PROMETHEUS_TOKEN`은 URL override가 아니다. `skydive-ui/src/DataPanels/HostResourceTrendPanel.tsx:243`와 `TopologyResourceData.ts:290`도 `3003`을 전달한다. `wall_system_vm_trend.go:21–77`은 NIC MAC/`node_network_info` 또는 `node_uname_info{nodename=...}`로 실제 `job,instance`를 찾아 다중 매칭을 거절하므로 재사용 가치가 있다. |
| Netdive 접속·Mold API | `N/netdive.yml`과 Agent `analyzers`, `config/config.go:116,139,194–213`, `netdive/config_netdive.py:19,45`가 Analyzer/Agent 및 Mold API 접근점을 가진다. monitor `python/config_netdive.py:62–119`는 재시작 중심이고 이전 전환 브랜치는 `19500`의 고정 health URL 사용. UI `src/Store.ts:115`와 `App.tsx:3148`의 origin/세션 기반 API·WS가 주요 경로. `src/api/api.ts:22`의 생성 SDK 기본 `http://localhost:8082/api`, `webpack.config.js:9–10`의 개발 기본값은 별도 fallback이다. |
| TLS·자동화 | 템플릿 `W/grafana/conf/defaults.ini`, `W/grafana/tls/wall.crt`/`wall.key` 설정, Netdive `N/tls/`, 시스템/Java trust, `mold.service.d/20-wall-env.conf`. monitor `configTrustStore():490` 및 `create_admin_apikey.py`, `create_noti_channel.py`, `test_noti_channel.py`, `update_noti_channel.py`의 Wall URL 생성. 포트 전환 이력은 스크립트의 URL도 `19400`으로 고정한다. 패키저는 설정의 인증서 경로·SHA와 파일 존재 확인만 기록하고 비밀 값·PEM 본문은 출력하지 않는다. |

[Mold Portal 설정](https://github.com/ablecloud-team/ablestack-cloud/blob/a95ca3f0ef7c40794da7db4903b857ee23da28e7/api/src/main/java/org/apache/cloudstack/config/ApiServiceConfiguration.java#L29) · [Netdive 호스트 추이](https://github.com/stardom3645/skydive/blob/1e32ebfbd2b8816a647b3cacfa7b114ea99815ad/api/server/wall_host_trend_api.go#L94) · [Netdive System VM 검색](https://github.com/stardom3645/skydive/blob/1e32ebfbd2b8816a647b3cacfa7b114ea99815ad/api/server/wall_system_vm_trend.go#L21)

### 실제 템플릿 DB 스캔

저장소의 예정 포트와 다르게 실제 seed는 `8081`/`8082`를 사용한다. 아래 수치는 해당 포트 문자열이 들어 있는 JSON 필드 수이며, 한 필드에 다른 포트가 함께 있을 수 있다. endpoint에 해당하지 않는 annotation과 Grafana 변수의 saved current 값도 포함한다. 둘 다 SQLite `quick_check=ok`, 조사 필드 JSON parse 오류 0이었다.

| 템플릿 오브젝트 | org | gfs |
| --- | --- | --- |
| 실제 대시보드 / 폴더 포함 dashboard 행 | 19 / 23 | 18 / 22 |
| dashboard.data | `3003×161, 3004×166, 3002×6, 3006×2, 9090×27, 8080×5, 3306×3, 8082×15` | `3003×109, 3004×108, 3002×6, 9090×27, 8080×5, 3306×3, 8082×14` |
| dashboard_version.data | 저장 버전 0행 | 3행, `8082×2, 9090×4, 8080×1, 3306×1` |
| alert_rule.data/annotations/labels | 57개, `3004×24, 8080×2, 9090×1, 9100×1` | 41개, `3004×9, 8080×2, 9090×1` |
| alert_rule_version | 0행 | 0행 |
| data_source.url/json_data, plugin_setting.json_data | DS 5개, `3001, 9095, 3306, 3100, 8081`. Plugin에도 `8081` | DS 4개, `3001, 3306, 3100, 8081`. Plugin에도 `8081` |

[Grafana 리소스별 포트 위치 TSV](DIPLO_WALL_DB_PORT_AUDIT.tsv)는 공식 monitor seed, Diplo 비교 ref 및 2026-01-09 seed의 4,051개 위치를 담았다. UID·JSON path·포트만 기록했다. 템플릿에서는 위 집계를 직접 확인했으며 TSV의 Git 위치가 다른 DB의 전체 내용 일치를 보증하지 않는다. [소스 포트·설정 참조 TSV](DIPLO_WALL_SOURCE_PORT_AUDIT.tsv)는 고정한 ref의 운영 경로에서 관련 포트·설정 키가 등장한 후보 527행을 기록한다. 후보에는 예제·주석이 포함될 수 있으며 적용 여부는 위 표와 실제 유닛 결과로 판단한다. 두 TSV와 동적 생성 함수 추적으로 전수 조사 범위를 재현할 수 있다. 기존 고객 DB와 Federation/Recording Rule, Cube 실제 listener, 이미지별 배포 설정은 `inspect` 단계에서 동일한 조회를 실행해야 해당 사이트 기준으로 완결된다.

## 5. 포트 의존성 개선

### 설정값과 수집 대상을 분리

1. `config_wall`이 이미 받는 `/etc/cluster.json` 배치 유형과 `--cube/--ccvm/--scvm` 입력을 노드 목록으로 재사용한다. 제품의 활성 systemd·Drop-in·conf와 Prometheus `GET /api/v1/status/config`, `GET /api/v1/targets`, 필요 시 `up`을 조회한다. `activeTargets.discoveredLabels.__address__`/`scrapeUrl`은 접속점, `labels.job/instance`는 현재 시계열 식별 값이다. DOWN·중복도 목록에 포함한다. 프로토콜·실효 접속점은 현장 설정에서 수집하고 새 사이트에서 값이 없을 때만 확인된 제품 기본값을 표시한다.
2. **우선순위.** 사용자가 지정한 사이트 override → 노드의 적용 중인 unit/config 및 승인된 이전 inventory → 기존 scrape 값 → 신규 설치 용도로만 문서화한 제품 기본값. 서로 다르면 실제 값과 의도 값을 나란히 보여 준다. HA/Standby가 자동으로 주소를 맡는 경우 소스는 VIP/활성 역할로 유지한다. 포트 후보를 넓게 스캔해 선택하지 않는다. IPv6 bracket/zone, FQDN, prefix, TLS SNI와 CA를 구조화된 URI로 처리한다.
3. 대상 생성 코드의 `configYaml()`에서 순수 함수 `render_managed_targets` 후보를 추출한다. 1차는 현재 static YAML의 관리된 scope만 patch한다. 2차는 선택적으로 동일 job·라벨을 유지하는 `file_sd_configs` 전환을 지원한다. `targets.d`의 관리 파일만 atomic rename하고 기존 static target은 동일 수집 대상 중복 여부를 확인한 뒤 최초 cutover 때만 이동한다. validation은 대상별 파일과 전체 YAML·rule을 함께 평가한다. `blackbox-tcp`는 exporter 주소와 probe 목적지 모델을 서로 다른 값으로 제공한다. [Prometheus 설정과 relabel](https://prometheus.io/docs/prometheus/latest/configuration/configuration/) · [Targets와 Status API](https://prometheus.io/docs/prometheus/latest/querying/api/)
4. **Cube 포트 변경은 별도 선택 작업.** Mold의 `cube.portal.port`는 브라우저 접근점용으로 재사용한다. 여러 Cube가 서로 다른 포트를 쓰면 전역 키 하나로 표현할 수 없어 노드별 override가 우선이다. Exporter에는 Cube host별 현재 유닛/라이선스 env를 재사용한다. 운영자가 직접 포트 변경을 선택한 경우에만 해당 socket/unit의 전환 계획, 기존 접근 유지, 접속 실패 시 복원, Prometheus 목적지 동기화 및 Grafana/경보 영향이 함께 드러난다. 발견만으로 unit·방화벽·`cube.portal.port`를 덮어쓰지 않는다. 제품 UI에서 동일 책임의 `AutoAlertBanner`/`OobmCubeUrl`도 나중에 기존 포트 리졸버를 이용한다.

### 이력과 쿼리 호환

- **지금 적용하는 원칙.** `job`, `instance`, `pingip`, namespace/cluster 등 현재 수집 라벨을 그대로 유지한다. 포트 유지 사이트에서 제품 query를 새 포트로 강제 변경하지 않는다. 포트가 실제 변경되는 2차 작업에서도 동일 장비·동일 job임을 확인할 수 있으면 `__address__`만 갱신하고 이전 `instance` 값을 명시적으로 유지할 수 있다. 같은 라벨을 쓰는 두 활성 스크레이퍼가 생기면 적용을 중단한다. probe의 `pingip`는 기존 조회 계약을 유지하고 새 서비스 구분은 별도 관리 사전에서 해석한다.
- **Grafana 변수와 Netdive.** 조직/클러스터와 job 범위를 먼저 정하고, `node_uname_info`의 `nodename`, `node_network_info`의 MAC, `libvirt_domain_info_meta`의 `domain/uuid` 정보를 검증된 인벤토리 식별자와 연결한다. libvirt의 모든 metric에 UUID가 있다는 가정을 피한다. `domain`만 있는 시계열은 유일성이 확보된 `job,instance,domain`으로 metadata와 연결한다. Grafana는 `label_values(..., instance)`로 실제 label 값을 변수로 가져오고 display text와 value를 별도 보존한다. Netdive는 현재 `resolveWallSystemVMExporter`의 MAC/hostname와 모호성 처리 패턴을 호스트에도 적용한다. legacy `port` 인자는 호환 fallback으로 유지하되 조회로 한 target이 확인되면 그 label을 사용한다.
- **Alert·Recording Rule.** Grafana 템플릿 변수를 Alert에서 직접 사용하지 않는다. 사이트 관리 대상 목록 또는 실제 metadata 조회에 따라 경보를 렌더링한다. 서비스 분류가 꼭 필요하면 실제 probe label과 일대일 매핑하는 별도의 metadata metric 또는 관리 Rule을 쓴다. 분류값을 모든 raw metric에 relabel로 추가하면 전체 라벨 집합이 달라져 새 시계열이 만들어지므로 첫 릴리스에서는 피한다. Site/Federation 영역이 섞인 `group_left` join, `count/sum`, 중복 수집, `label_replace "(.*):.*"`의 IPv6/호스트 충돌을 fixture와 실측으로 검증한다.
- **실제로 라벨을 바꾸는 경우.** Prometheus는 metric 이름과 전체 라벨 집합으로 시계열을 구분한다. 이전 TSDB 샘플은 기존 라벨 그대로 남고 새 라벨은 별도 시계열이다. `rate`를 시계열별로 계산한 뒤 합산해야 하고 같은 대상의 겹치는 기간을 중복 합산하면 안 된다. 필요하면 이전/이후의 time range를 나누어 별칭 매핑으로 조회한다. 새로운 시계열에서 첫 rate window와 `for` 타이머·silence 매칭·known alerts가 달라질 수 있다. raw TSDB rewrite는 범위에서 제외한다. [Prometheus 데이터 모델](https://prometheus.io/docs/concepts/data_model/) · [Prometheus Federation](https://prometheus.io/docs/prometheus/latest/federation/)

## 6. 도구 구조와 실행 절차

CLI 이름은 설계안이다. 이 단계에서 도구 실행파일은 만들지 않았다.

```text
wall-package inspect --role diplo-ccvm --root /
wall-package build --root / --inventory template-inventory.json --profiles wall-content,wall-collector
wall-update inspect --bundle <bundle>
wall-update plan --bundle <bundle> --site <site-overrides> --out <plan>
wall-update apply --plan <plan> --approve <plan-sha256>
wall-update verify --transaction <id>
wall-update rollback --transaction <id>
```

| 단계 | 동작과 확인 기준 |
| --- | --- |
| 템플릿 inspect | Diplo 출처, image UUID/QCOW2 digest, build ID, unit 상태·ExecStart에서 필요한 항목, package ownership, OS/ABI·파일 mode/owner/SELinux·capability, data·config path, secret 참조, DB schema/지원 API, 템플릿 실파일의 SHA-256 수집. Git ref와 비교 해시는 별도 참조 필드에 기록. secrets는 값 대신 지정된 파일의 존재와 적용 위치만 수록. |
| build | inventory에 기록한 템플릿 경로에서 allowlist 파일을 읽고 inspect 시점 해시와 비교. 스냅샷 또는 파일이 달라지거나 원본을 찾지 못하면 영향받은 프로필 생성을 보류. symlink 대상은 스냅샷 내부 검증. DB 객체 추출 때 버전별 API 모델·UID 관계 검증. profile별 payload/manifest와 서명·SHA-256을 생성하고 배포 전 offline 재검증. manifest에는 역할, package name/NEVRA, build commit/버전, payload SHA-256, 이전 지원범위, API·TSDB schema 범위, 의존, 경로, owner/mode, 파일별 적용 정책 및 비호환 조합을 기록. |
| 현장 inspect/plan | 서명/해시·버전·플랫폼·inode/공간·mount·DB·HA 역할을 먼저 검증. live API/파일 읽기 후 기존·새 값, job·UID별 변경/충돌, 실행 명령, service impact/중단, rollback point를 출력. 파일/객체 baseline hash와 intended hash를 묶은 계획만 승인 대상. 민감 값은 로그와 diff에서 마스킹. dry-run은 파일, DB 및 systemd를 바꾸지 않는다. |
| backup/stage | 사이트 단위 lock과 각 CCVM/노드의 lock을 취득. runtime 상태 및 구성의 변경 여부를 다시 확인. 동일 파일시스템에 새 파일을 준비하고 checksum·메타데이터를 확인. 기존 configs·units·drop-ins·plugin bundle·기존 바이너리와 API 객체, DB snapshot을 보존. snapshot 공간·복구 판정 실패 시 적용 전 정지하며 기존 파일을 지워 공간을 확보하지 않는다. |
| apply | 구성 validate → 선택된 제품 파일/리소스 → 필요한 최소 service reload/restart 순서. Hash가 같으면 건너뛰고 units·plugins·rule group·cron을 중복 생성하지 않는다. 변경은 staging + rename 또는 승인된 버전 경로 switch로 처리한다. mount/SELinux/owner/mode, 실행 플래그가 기존 경로와 일치하는지 확인. 다른 실행 중 수정이 생기면 계획 전체 또는 해당 리소스 갱신을 중단한다. 고객 Cube/SCVM으로 무조건 SSH하지 않는다. |
| verify/commit | 새 프로세스의 executable·build version·health·config hash와 실제 query를 함께 확인한다. 사전 기준보다 target/agent/경보 누락, 중복·새 오류·인증 실패가 늘면 commit하지 않는다. 재사용할 ref/객체 해시와 마지막 성공 단계를 저장한다. 변경 처리 전에 이전 상태와 의도가 복구 가능한 형태여야 한다. |
| rollback/retry | 각 작업의 이전·새 상태, 실행 결과, 확인 시간과 되돌리기 절차를 로컬 journal에 기록. 중단된 실행은 파일과 API 재조회로 반영 여부부터 확인한 후 resume 또는 rollback. 적용 후 고객 변경분이 발견되면 객체 단위 conflict로 표시하고 보존. 파일 복원, object 복원, 대상별 재검증을 의존성의 역순으로 수행한다. DB/TSDB rollback은 다음 장의 범위를 적용한다. |

**기존 구현 재사용**은 변경 범위가 좁은 곳부터 한다. `config_wall.py`의 입력 처리·배치 유형·job 이름·promtool 검사, `wall_release.py`의 로컬 버전 읽기와 atomic write, `config_loki.py`의 역할별 입력 파일과 hostname 렌더, Netdive System VM의 label 검색, Mold의 구성 조회를 우선 사용한다. `initDB`, 전체 DB UPDATE, 전체 원격 restart와 기존 `%post`는 이 업데이트 경로에서 호출하지 않는다. 설정 렌더러와 적용 동작을 나누면 기존 Cockpit 호출의 동작을 유지한 채 호환 테스트를 추가할 수 있다.

## 7. 서비스 영향도와 롤백

| 적용 종류 | 영향 및 검증 | 롤백 계약 |
| --- | --- | --- |
| Grafana 제품 리소스만 | 일반적으로 프로세스 재기동 없이 API 변경. 패널/경보 평가·권한·Mold 연동을 재검증. Ruler의 사용 중 group은 임계값·평가·notification route를 샌드박스에서 먼저 확인. | 리소스별 이전 JSON/UID/version을 되돌린다. 사용자 동시 수정은 보존. Grafana DB 전체 교체는 원칙적으로 사용하지 않는다. |
| Grafana 바이너리/플러그인 | 제한된 Grafana 중단과 manifest 캐시 갱신. 기존 user DB의 `migration_log`, api keys/SAs, `secureJsonData`와 `secret_key` 일치 검사. 파일 하나만 또는 출처가 다른 manifest와 JS를 섞어 배치하지 않는다. | 버전이 같고 schema 미변경이면 기존 빌드와 plugin 복원. schema가 바뀌면 이전 바이너리가 새 DB를 열 수 있다는 가정으로 되돌리지 않는다. 첫 사전 검증은 SQLite backup API 또는 멈춘 인스턴스의 일관된 복사본으로 한다. 마이그레이션 복원은 동일 **현장 사전 백업**에 한하며, 기록 이후 사용자 쓰기·경보 상태 손실 범위를 확인한 별도 복구 작업이며 seed DB를 적용하는 작업과 무관하다. 대상이 MySQL/Postgres면 그 DB의 일관된 백업 방식을 사용한다. |
| Prometheus 설정만 | staged `promtool check config`, `check rules`, Rules 테스트. 설정 reload가 가능하면 기존 SIGHUP/로컬 공식 lifecycle 경로를 사용한다. API를 쓰기 위해 public lifecycle을 새로 열지 않는다. `/-/ready`, targets·rules·경보·Federation freshness 및 이전 기간 query 확인. | YAML·관리 target 파일 교체 후 재로드. 바이너리 변경은 restart와 WAL replay/수집 공백 발생 가능. 대상 버전 전환은 기존 DB 복제본에서 앞·뒤 버전으로 WAL/blocks/read를 확인한 경우만 허용. 호환 불명 시 사전 스토리지 snapshot으로 복원하며 cutover 이후 TSDB 데이터 보존 방식 또는 손실 구간을 계획에 명시. |
| Loki/Promtail | Loki ready, 과거·신규 로그 조회, 호스트 labels·다중 라인 파싱, position 증가 검증. Loki 재기동 및 Promtail 재시작 동안 수집 지연 또는 로그 회전으로 누락이 생길 수 있다. | Loki index·chunks·WAL·object-store를 동일 시점에 복원할 수 있어야 한다. 새 schema/entry가 쓰였다면 구버전이 읽을 수 있는 범위를 먼저 시험한다. Promtail의 positions를 무조건 과거로 되돌리면 재수집되므로 현재 offset과 로테이션을 대조한다. Promtail은 upstream 지원 종료 상태다. 이 설계는 템플릿과의 호환을 우선하고 Alloy 전환을 독립 테스트 과제로 둔다. |
| Netdive Analyzer·Agent | Analyzer WS 재접속과 topology 재동기화. topology/probe 결과, manual mapping, event history, Mold API/DB, 콘솔, 호스트·VM trend의 버전별 교차 호환 검증. | SQLite coherent backup, 동일 `secret`/암호화 키, etcd snapshot, 구성 backend의 스냅샷을 준비. schema 변화 이후 다운그레이드는 Git 소스만으로 보장할 수 없어 복구점과 수동 매핑/이벤트 유실 범위를 리허설에서 확인. Agent는 목록을 기록하고 바뀐 노드만 역순으로 돌린다. |
| TLS·Cube·Mold | 기본 프로필에서는 리스너·인증서·방화벽·Mold DB/서비스를 건드리지 않는다. 각 소비자의 DNS/URL/CA/API 응답을 검증한다. 현장 override 변경 프로필은 호환성 검증 후 별도 승인한다. | 래퍼 및 사용 중인 endpoint 설정을 기존 값으로 복원하고 auth/TLS를 다시 확인. Root CA key나 다른 사이트 토큰은 패키지에 제공하지 않는다. |

Grafana의 `migration_log`, Netdive의 `schema_migrations`와 실제 저장소 설정을 stage 시작 전후로 비교한다. Prometheus 2.x→3.x 또는 Loki 2.x→3.x는 대상 버전/기능에 따라 migration이 필요한 조건이므로 대상에서 곧바로 올릴 경로로 가정하지 않는다. 복제본에서 상향·재시작·역방향 판독을 검증하기 전에는 컨텐츠/설정 프로필만 승인할 수 있다. Prometheus TSDB에는 일반 NFS를 권장하지 않는다는 upstream 제약이 있으므로 실측 `findmnt`와 현재 정상 동작 증거를 요구한다. 본 작업에서 스토리지 이동을 자동화하지 않는다. [Grafana DB 백업](https://grafana.com/docs/grafana/latest/administration/back-up-grafana/) · [Prometheus 저장소](https://prometheus.io/docs/prometheus/latest/storage/) · [Prometheus 3.x 마이그레이션](https://prometheus.io/docs/prometheus/latest/migration/) · [Promtail 지원 종료](https://grafana.com/docs/loki/latest/send-data/promtail/)

## 8. 단계별 개발과 승인 기준

| 단계 | 산출물 | 테스트와 통과 기준 |
| --- | --- | --- |
| 0. 출처/호환성 목록 | 생성 시점 Diplo 이미지 ID, 호스트 manifest, 대표 과거 사이트(EL8/EL9와 HCI/Standalone, 구형/최신 Mold 조합)별 검사 결과 | 실제 image/overlay/RBD digest, systemd effective listeners, query endpoints, TLS 체인, Grafana/Netdive schema, 상태와 경로, Cube/SCVM agent version, 디스크/inode, repo→템플릿 drift를 재현. |
| 1. 읽기 전용 inspect/package/plan | 서명된 manifest, 오프라인 bundle·검증기와 drift report | offline 환경에서 변조, symlink 탈출, 경로 충돌, 아키텍처/ABI 문제, 누락 dependencies, 임시 저장 공간과 mount mismatch를 감지. dry-run 반복 후 파일·서비스·DB에 차이 없음. |
| 2. Wall 기본 리소스 | org/gfs 제품 UID allowlist와 3-way 적용기 | Defaults, 사용자 수정, 신규 UID, 동일 UID 충돌, 다른 org/site DS 매핑, provenance, 부분 실패·동시 수정·재실행·API rollback 검증. Mold에서 경보 읽기/임계값 쓰기·silence, Portal 링크와 사용자 대시보드·개인 경보·정책 보존 확인. |
| 3. 수집 설정과 포트 개선 | config_wall adapter, 읽기용 타깃 resolver, 제품 패널/Alert·Netdive query 변경 후보 | `9090/19090`처럼 포트가 다른 Cube, `3003` 및 사용자 지정 exporter, FQDN/IPv4/IPv6, TCP/ICMP target 분리, down/중복/host 추가·제거, managed/non-managed 병합. HCI/Standalone의 job/Glue, Kubernetes Federation의 샘플·match·namespace·인증, 업그레이드 전후 `instance/job` 및 과거 구간 조회 검증. |
| 4. 바이너리 프로필 | CCVM/Exporter 버전 매트릭스와 롤백 연습 결과 | Grafana 동일 빌드 자산 로그인과 DS health, Prometheus WAL/TSDB과 집계, Loki 옛/새 로그·positions·retention, 오래된 Cube ABI/agent와 새 Analyzer의 WS·토폴로지를 시험. schema 불가역 시 운영 전 복구점과 허용 중단/유실 합의. |
| 5. 운영 파일럿 | 사이트별 승인 plan, 실행·검증 journal과 복구 절차 | 테스트 복제본에서 단전/중간 kill, 동시 저장, 재실행 및 롤백 성공. 이후 고객 시점에서 승인한 단일 사이트와 최소 프로필을 적용. 운영 시도와 대상 확대는 별도 실행 단계. |

### 검증 범위와 확정이 필요한 항목

- **템플릿 확인 완료** — OS/RPM 및 파일·유닛·설정 포트, 설치 바이너리 버전, Podman 이미지 목록, org/gfs 기본 DB 무결성·포트 집계. 두 TSV는 Git 비교 자료이며 템플릿 DB의 UID별 전체 인벤토리는 원본에서 추출할 항목이다. 템플릿이 미기동 상태여서 API·TLS 연결·수집 성공을 시험하지 않았다.
- **운영 적용 전 확인** — 파일럿 사이트의 CCVM/Cube/SCVM/Agent 실제 버전과 포트, Mold의 실제 HTTP/HTTPS와 SNI, Prometheus/Loki 실제 mount·WAL·schema, Federation/Rule includes, Grafana DB 보존과 배포된 UI 자산의 provenance, Netdive etcd·persistent topology 및 Agent 혼용 조합, 현재 배포 이미지의 digest. 활성 제품 서비스와 고객 데이터에 대한 적용·재시작은 이 단계에서 수행하지 않았다.

### 템플릿에서 기록한 식별 해시

| 상대 경로 | SHA-256 |
| --- | --- |
| `W/python/config_wall.py` | `257f6093fb545614af19d80b96e026aa59af1ee0134446f80186996a3c359d58` |
| `W/prometheus/prometheus.yml` | `257925c159ac093058768977738b8b4f1e7035cf32458f1f164786beb3388509` |
| `W/loki/loki-local-config.yaml` | `e800b64fb65c042e8ba6e03fdd799aaee2f3cd6f0b0e8aa4bde3c791e56b7568` |
| `W/grafana/data/grafana_org.db` | `21a05087647ac2ab5182f1972406dbf73a6ebc2167e311b9bbf9a9de63c4df8c` |
| `W/grafana/data/grafana_gfs.db` | `92cb4b2d31c9c5fc3bde5b66a7c686c5a1e727ea3dd4353392af1a62b207d308` |
| `N/ablestack-netdive` | `d3170bd3180fb0077dc0e178b765bbffc344ae118613f1c66752803b266726bf` |

문서와 감사 목록은 UI 개발 checkout 밖에 저장했다. 조사에 사용한 Git 원본, 현장 서비스 및 설정을 변경하지 않았다.
