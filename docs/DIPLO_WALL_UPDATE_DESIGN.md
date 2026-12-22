# ABLESTACK Diplo Wall 재구성 기반 업데이트 설계

## 결정

최신 Diplo CCVM의 승인된 실파일을 한 번들로 이관한다. 대상 CCVM에서 제품 파일과 `grafana_org.db` 및 `grafana_gfs.db`를 준비한 뒤, **Cube Cockpit의 기존 모니터링 센터 구성 기능**을 다시 실행한다. 기존 `config_wall.py::initDB()`가 사이트 유형에 맞는 새 제품 DB를 `grafana.db`로 복사한다. 후속 Python 구성 함수에서 사이트 연결 설정과 새 제품 쿼리를 갱신한다.

운영 Grafana DB의 대시보드·경보·계정 등을 새 DB에 개별 병합하지 않는다. 기존 DB는 롤백용 일관된 백업으로 남긴다. 기존 사용자 정의 대시보드·경보·이력·사용자 및 서비스 계정은 새 seed에 자동으로 이어지지 않는다. Mold·Infinity 등 현장의 인증 연결은 승인된 로컬 자격증명으로 재설정한 뒤 정상 동작을 확인한다. 인증서·개인 키, Prometheus TSDB, Loki 로그, Promtail 위치 정보, Netdive 상태와 현장 포트는 보존한다.

## 1. 기존 진입점과 SQL 처리

조사 기준은 원격 Diplo Cockpit `74fbbc02b3`, 확보한 Diplo 구성 스크립트 사본과 monitor 비교본 및 org/gfs 제품 DB 사본이다. 현재 템플릿에는 SSH 네트워크 경로가 없어 실제 설치 파일 재검증이 남았다. Git 사본과 과거 템플릿에서 해시가 달랐으므로 Git은 동작과 차이를 조사하는 자료로 사용한다. [Diplo Cockpit 진입점](https://github.com/ablecloud-team/ablestack-cockpit-plugin/blob/74fbbc02b39b5a6a67889161c3e4fbb560480bd1/src/features/wall-monitoring-wizard.js#L405)

| 단계 | 확인한 기존 동작 | 새 설계에서의 처리 |
| --- | --- | --- |
| Cockpit 모니터링 센터 구성 | `config_netdive.py config` → `start_services.py stop` → `config_wall.py config --ccvm ... --cube ... [--scvm ...]` → `start_services.py start` 순이다. 별도 카드 메뉴의 `config_wall.py update`는 호스트 변경 경로다. | 동일 화면과 `config` 경로를 재사용한다. 시작 전 Netdive 단계도 서비스를 건드릴 수 있으므로 새 파일·설정과 백업은 화면 실행 전에 준비한다. |
| `initDB()` | HCI 및 HCI-filesystem은 `W/grafana/data/grafana_org.db`, 나머지는 `grafana_gfs.db`를 `grafana.db`로 강제 복사하고 WAL/SHM을 제거한다. | 새 seed 두 개만 배치한다. 운영 `grafana.db`를 번들로 보내거나 사전에 덮어쓰지 않는다. Grafana가 정지했고 기존 DB 백업이 일관된 상태임을 확인한 뒤 기존 함수가 전체 교체를 수행한다. |
| `configTrustStore()` | Wall CA 파일을 OS trust anchor에 복사하고 Java truststore alias를 교체한다. | 번들은 CA·인증서·개인 키를 가져가지 않는다. 현장 CA fingerprint가 같으면 인증 재등록을 생략하거나 기존 값을 재사용하도록 조사한다. alias 충돌과 호스트 공유 truststore를 포함해 백업·승인 범위를 확인한다. |
| `configYaml()` | `/etc/cluster.json`과 전달 IP를 바탕으로 제품 job의 첫 `static_configs` 대상과 Blackbox `replacement`를 갱신한다. IP에 Python 고정 포트를 붙인다. Standalone의 SCVM job을 제거하는 구현이 있고, 저장된 YAML 전체를 다시 쓴다. | 기존 job 생성과 YAML 작성 경로를 재사용한다. 제품 job의 필드만 변경하고 현장 고유 job, 추가 static group, Rule include, Federation, remote-write 및 TLS 옵션을 보존하는지 확인한다. |
| `configIni()` | Grafana `defaults.ini`의 `[server].domain`에 첫 CCVM IP를 넣는다. | 사이트가 쓰는 FQDN·`root_url`·scheme·listener 및 기존 cert/key 경로를 명시적으로 보존한다. IP fallback은 별도 설정이 없는 현장에 한한다. |
| `configDS()`/`glueDsUpdate` | SQLite에서 `data_source.url`을 이름으로 갱신한다. 비교본은 Wall `localhost:3001`, Mold DB `localhost:3306`, Infinity `https://ccvm:8081`을 사용하며 Glue에는 SCVM 주소와 포트를 쓴다. | 기존 데이터소스 갱신 함수에 현장 endpoint를 전달하고 SQL 파라미터를 바인딩한다. 조직·데이터소스 역할/UID 범위를 확인한다. Glue cron도 동일 설정을 읽어 재기동 이후 원래 포트로 돌아가지 않게 한다. |
| `configSkydiveLink()` | org 1의 `dashboard.data` 중 기존 `:8082`를 포함한 행에서 IPv4 기반 링크를 `https://<CCVM-IP>:8082`로 수정한다. | 제품 Netdive 링크 경로를 재사용하되 실제 scheme·FQDN·포트를 사용한다. URL 객체를 비교하고 제품 Netdive 링크에만 적용한다. 사용자 정보, DS URL, 패널·변수·경보 쿼리 및 저장 버전은 이 함수의 현재 수정 범위 밖이다. |
| `configMoldUserDashboard()` | 제품 VM 대시보드의 UID/slug를 읽어 Mold DB의 `monitoring.wall.portal.vm.uri`를 갱신한다. | 필요한 포털 URI만 사전 백업하고 변경·복구한다. Mold의 API 주소 설정·토큰·DB 스키마를 이 업데이트에서 일괄 변경하지 않는다. |
| 로그·서비스·릴리스 | `config_loki.py`가 역할별 Promtail 입력을 읽어 현장 설정을 생성하고 원격 서비스를 기동한다. `configWallRelease()`는 Mold 빌드 버전을 Wall 표기에 반영한다. | 기존 파일명과 생성 함수를 유지한다. 로그 push 목적지, TLS·tenant·position을 현장 값으로 이어간다. 외부 Cube/SCVM 접근과 실패 처리, Prometheus `promtool check config` 실행 시점을 재구성 전 검증한다. |

`W`는 `/usr/share/ablestack/ablestack-wall`이다. 확보한 구성 스크립트의 HCI 분기에는 셸이 `/nfs/prometheus/`를 삭제 인수로 해석하는 `rm -rf cd /nfs/prometheus/` 호출이 있었다. **운영에서 재구성하기 전에 해당 경로의 삭제 호출을 제거하고, 검증된 원본으로만 패키징한다.** 패키저도 해당 삭제 패턴을 검사한다. 기타 명령의 데이터 삭제나 side effect는 코드 검토와 복제본 리허설에서 확인한다. 문자열 검사만으로 스크립트의 모든 동작을 보증할 수는 없다.

## 2. 패키징 범위와 파일 정책

`wall-reconfigure`는 기존 4개 실행 파일 프로필과 재구성 파일을 묶는 독립 프로필이다. 원본 절대 경로와 SHA-256을 승인한 템플릿 또는 읽기 전용 복제본에서만 읽는다. 바이너리·자산은 `payload/usr/…`, 승인된 구성 파일과 두 Grafana seed는 `payload/reconfigure/…`에 원본 바이트를 유지해 넣는다. 전체 압축을 운영 설치 경로에 풀어 적용하는 방식은 사용하지 않는다. [재구성용 번들 사용법](PACKAGING.md)

| 파일 그룹 | 교체·추가·보존 정책 |
| --- | --- |
| Grafana, Prometheus, Loki, Promtail, CCVM Exporter, Netdive Analyzer 실행 파일과 제품 자산 | 검증한 동일 빌드의 대응 제품 파일을 교체 또는 추가한다. Grafana 앱 매니페스트와 참조 자산을 함께 배치한다. 이전 Grafana 서버·프런트엔드 및 Netdive Analyzer 바이너리를 롤백에 보관한다. |
| Grafana `grafana_org.db` 및 `grafana_gfs.db` | 템플릿의 제품 seed 두 개를 보관 경로에 배치한다. 실제 서비스 DB 교체는 `initDB()`에서 한 번 수행한다. SQLite 무결성·sidecar·원본 해시와 인증자료를 패키징 전에 검사한다. 현재 비교 DB는 API 키·사용자 인증 기록·secret 저장소가 있어 그대로 수록할 수 없다. 템플릿 관리자가 제품 DB의 허용 상태를 확인하고 인증자료가 제거된 제품 seed를 제공해야 한다. 패키저는 seed를 자동으로 지우거나 수정하지 않는다. |
| Python `config_wall.py`, `config_loki.py`, `config_netdive.py`, `start_services.py` 및 동반 파일 | 승인된 버전의 제품 파일을 교체·추가한다. `wall_release.py` 등 import로 확인된 동반 파일과 승인 wheel을 함께 준비한다. 실제 스크립트에 인증값 하드코딩 또는 데이터 삭제 동작이 남아 있으면 패키징을 거부한다. |
| Prometheus YAML·Rule, Loki/Netdive YAML, Exporter YAML, Grafana 기본 INI 및 provisioning | 원본 제품 기본 설정을 수록한다. 적용 전 기존 파일을 백업하고 기존 구성 함수가 명시한 제품 소유 필드와 신규 기본값을 반영한다. 현장의 scrape 설정·Rule·Federation·Loki storage schema·Netdive DB/etcd 연결과 인증, Grafana의 사이트 override를 유지한다. 템플릿 Rule은 실제 참조되는 승인 파일만 포함한다. |
| Promtail 템플릿 | 역할별 원본 이름과 `config_loki.py`의 생성 계약을 유지한다. 생성된 현장 YAML과 위치 파일을 직접 교체하지 않는다. |
| Systemd 유닛·Grafana sysconfig | 템플릿의 승인된 제품 유닛을 참조해 교체·추가 대상을 정한다. 현장 drop-in·override·`EnvironmentFile`의 실제 값, 서비스 계정·enabled 상태는 보존한다. 기존 프로토콜과 포트를 중앙 HTTPS나 새 포트로 이전하지 않는다. |
| 제거 | 신규 번들에서 빠졌다는 이유로 기존 파일을 제거하지 않는다. 이전에 제품이 소유했고, 신규 프로필에서 불필요하며, 서비스·플러그인에서 더 이상 참조하지 않는 경로를 확인해 목록으로 승인한다. 이전 해시·타입이 일치하는 파일만 백업 후 제거한다. 이름 추정, 디렉터리 재귀 삭제, 운영 데이터 청소는 제외한다. |

## 3. 사이트 포트가 다른 경우

**현재 구성 코드는 완전한 포트 적응을 제공하지 않는다.** 확보한 스크립트의 `configDS()`와 `configSkydiveLink()`만 분리해 두 제품 DB의 메모리 복사본에 실행했다. 예제 CCVM 주소로 활성 대시보드의 Netdive 링크는 org 15행·gfs 14행이 바뀌었다. `dashboard_version`, `alert_rule`, Infinity plugin 설정에는 변경이 없었다. `3002`·`3003`·`3004`·`8080`·`9090`의 쿼리와 변수 참조도 남았다. 테스트 DB의 데이터소스 URL은 이미 비교 스크립트의 기본값과 같았다. 이는 사이트 포트가 달라도 기존 로직이 자동으로 처리한다는 근거가 되지 않는다.

같은 스크립트의 수집 대상 생성 함수만 분리해 임시 HCI 설정에 실행하니 Cube node는 `3003`, libvirt는 `3002`, process는 `3004`, Blackbox의 Cube Portal은 `9090`으로 생성됐다. 예를 들어 Cube Portal이 `19090`인 대상이라도 이 생성 함수에 주소만 전달하면 `9090`이 남는다.

테스트 CCVM에서 서비스가 읽는 설정과 리스너를 대조했다. 포트 사전 점검은 아래 설정을 출발점으로 삼고, 각 호스트에서 활성 유닛과 실행 인수가 가리키는 경로를 확인한다.

| 항목 | 테스트 CCVM에서 확인한 설정 위치 |
| --- | --- |
| Grafana | `grafana-server.service`의 `--config`가 가리키는 `W/grafana/conf/defaults.ini`의 `[server]`. 유닛의 환경 변수와 drop-in도 확인한다. |
| Prometheus 및 CCVM Exporter | `/etc/systemd/system/`의 `prometheus.service`, `node-exporter.service`, `process-exporter.service`, `blackbox-exporter.service`에 있는 리스너 인수와 활성 override. |
| Prometheus 수집 대상 | `--config.file`이 가리키는 `W/prometheus/prometheus.yml`의 대상과 Blackbox relabel. 활성 대상에서 Cube·SCVM·CCVM의 job별 주소·포트와 라벨을 확인한다. Blackbox exporter 주소와 실제 probe 대상은 각각 읽는다. |
| Cockpit | CCVM의 `cockpit.socket` 및 `/etc/systemd/system/cockpit.socket.d/cockpit-listen.conf`의 `ListenStream`. Cube의 포트는 해당 호스트의 설정 또는 기존 Blackbox 대상과 probe 결과에서 확인한다. |
| Mold 및 DB | `/etc/cloudstack/management/server.properties`의 `http.port`·`https.port`, `/etc/my.cnf.d/ablestack.cnf`의 `port`. |
| Loki 및 Promtail | `W/loki/loki-local-config.yaml`과 `W/promtail/promtail-local-config.yaml`의 `server.http_listen_port`, Promtail의 `clients[].url`. |
| Netdive Analyzer | `netdive-analyzer.service`의 `--conf`가 가리키는 `/usr/share/ablestack/ablestack-netdive/netdive.yml`의 `analyzer.listen`. |

1. **교체할 파일을 건드리기 전에 현장 값을 확정한다.** 서비스가 읽는 설정·환경 변수·실행 인수를 실제 리스너와 대조한다. 수집 대상은 활성 Prometheus 설정과 대상 상태로 확인하고, Grafana 데이터소스와 포털 URL은 접속 설정으로 별도 확인한다. `/etc/cluster.json`은 호스트·역할을 식별하는 데 사용한다. 적용 미리보기에 역할·호스트·서비스별 주소, 프로토콜, 포트, 수집 라벨 및 출처를 표시하고, 확정값을 사이트 내부 백업에 함께 저장한다. 인증 값은 이 목록에서 제외한다. 설정과 실행 상태가 다르거나 필수 값을 확정하지 못하면 파일 교체 전에 확인한다. 템플릿 기본값은 사이트에 없던 신규 항목에 사용한다.
2. **기존 수집 설정 함수에서 사용.** `configYaml()`의 endpoint 생성과 Blackbox relabel, `configDS()` 및 `gluePrometheusIpUpdate()`의 URL, `configIni()`와 `configSkydiveLink()`의 URL·도메인이 동일한 현장 값을 참조한다. `config_loki.py`의 push 설정 및 Netdive 연결도 현장 값을 유지한다. 기존 scrape 라벨이 의도적으로 주소/포트와 다르면 라벨을 별도로 보존한다.
3. **새 DB 안에서만 제품 쿼리 보정.** `initDB()` 이후 Grafana 기동 전에 기존 SQLite 구성 함수와 같은 경로에서, 제품 UID·필드가 확인된 쿼리·변수·링크·경보 JSON만 구조적으로 수정한다. `instance`와 `pingip`에는 실제 수집 라벨을 사용하고, `http`/`https` URL의 scheme·hostname·port는 의미별로 처리한다. 저장 버전에 제품 포트가 남으면 제품 seed에서 승인된 대상만 같은 레코드 단위로 처리할지 검증한다. DB 전체 문자열 치환, 다른 서비스 숫자의 전역 치환 및 기존 고객 DB와의 객체 병합은 제외한다.
4. **확정과 검증.** JSON이 TEXT/BLOB이면 기존 저장 형식을 유지하고, SQL 파라미터·트랜잭션과 `PRAGMA quick_check`를 사용한다. `promtool check config`, 기존 및 신규 시계열 조회, 경보 평가, Grafana 기동/로그인, Mold Wall 포털과 `/api/user`, Infinity 규칙 조회, Loki 신규 로그, Netdive 연결을 비교한다. 고정 포트가 남은 필드가 있는 경우 적용 준비 완료로 처리하지 않는다.

[포트 사전 점검 구현](SITE-PORT-PREFLIGHT.md)은 대상의 실효 포트를 조회해 CCVM의 `properties/pending.site-ports.json`에 저장한다. 기존 Cockpit 호출은 그대로 두고 `config_wall.py`가 프로필을 자동으로 읽는다. 마법사를 실행하기 전에 CCVM의 `checkSitePorts`로 프로필을 확인한다. 서비스별 포트가 호스트마다 달라 기존 구성 함수가 표현할 수 없는 경우 사전 점검에서 검출한다. 실제 배포와 재구성은 업데이트 적용 단계에서 검증한다.

소스 기준 하드코딩과 저장 필드의 상세 위치는 [소스 포트 감사](DIPLO_WALL_SOURCE_PORT_AUDIT.tsv) 및 [Grafana seed 포트 감사](DIPLO_WALL_DB_PORT_AUDIT.tsv)에 있다. 이 자료는 비교용 Git 사본에서 생성했으며 현재 템플릿의 실제 포트나 실제 배포 seed의 증명은 아니다.

## 4. 대상 CCVM 적용과 롤백

1. **검증과 백업.** `update-wall.sh apply`에서 번들 무결성과 설치 경로를 검증하고 현재 포트를 확인한다. 대상 파일과 `properties/`를 백업하고, 활성 CCVM Wall 유닛만 정지한 뒤 SQLite로 운영 DB 백업을 완료한다. Mold 및 MySQL은 기존 실행 상태를 유지한다. Cockpit 재구성까지 포함한 복구에는 현장 Mold 포털 URI, cron, 인증서·키·신뢰 등 재구성에서 변경될 수 있는 설정을 별도 보관한다.
2. **스테이징과 교체.** 승인된 제품 파일만 원자적으로 교체·추가하고, `properties/`와 포트 프로필을 보존한다. Prometheus·Loki·Netdive·Exporter 유닛과 설정을 교체할 때는 기존 리스너 인수와 site override를 유지한다. 제품 파일 배치 후 `checkSitePorts`로 프로필을 확인한다. 기존 데이터·인증서·키·DS 비밀 값은 사이트 밖으로 내보내지 않는다. 제거 목록이 승인된 경우에만 검증된 구 제품 파일을 다룬다. Grafana DB 교체는 다음 단계의 기존 구성 함수에 맡긴다.
3. **Cockpit 재구성.** 복제본에서 HCI 및 Standalone/GFS 경로, HCI-filesystem의 seed/SCVM 조합과 실제 헬스 체크를 통과한 구성으로 기존 모니터링 센터 화면을 실행한다. 서비스 재기동 전후에 기존 포트 접근, Prometheus 과거 쿼리/Federation, Loki 과거/신규 로그, Grafana 제품 DB 및 인증 연동을 검증한다. 원격 Agent/Exporter 업그레이드는 실제 데이터 계약 불일치가 확인된 경우 별도로 계획한다.
4. **롤백.** 구성 또는 검증 실패 시 Writer를 멈추고 기존 바이너리·설정·유닛·trust와 생성 파일을 확인한 백업에서 복원한다. 일관된 Grafana 백업과 기존 암호화 키를 같은 시점으로 맞추고 Mold URI·cron·서비스·대상 수집을 검증한다. Grafana DB 교체 이후 생성된 객체와 경보 이력은 롤백 DB에 포함되지 않는다. 시계열과 로그는 기존 저장 경로를 유지하며 새 포맷으로 써진 경우의 바이너리 호환성과 복구 시점을 복제본에서 확인한다.

## 현재 구현과 적용 전 검증

패키저는 검토 해시가 일치하는 제품 파일과 인증자료 게이트를 통과한 `org`/`gfs` seed를 `wall-reconfigure`에 담는다. 업데이트 도구는 검증된 번들에서 승인 제품 파일을 배치하고 교체 도중 실패하면 원래 파일을 복구한다. 기존 Cockpit에서 전체 재구성을 실행한 후의 시스템 복구와 신규 바이너리의 수집 데이터 포맷 호환성은 복제 환경에서 별도로 검증해야 한다. [실행 및 복구 범위](SITE-PORT-PREFLIGHT.md)
