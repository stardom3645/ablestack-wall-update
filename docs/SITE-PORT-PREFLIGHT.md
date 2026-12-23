# 대상 Diplo·Europa CCVM 포트 사전 점검

서비스가 동작하는 대상 CCVM에서, 번들 파일을 배치하거나 서비스를 정지하기 전에 실행한다. 서비스 PID와 TCP 리스너 확인에는 CCVM 관리자 권한이, YAML 파싱에는 Python 3 및 PyYAML이 필요하다. 업데이트 준비 명령의 성공 종료를 확인한 뒤에 파일 교체를 시작한다.

```sh
./update/update-wall.sh prepare
```

포트 검증이 성공하면 기존 `properties/`에 임시 파일을 권한 `0600`으로 저장한 뒤 `/usr/share/ablestack/ablestack-wall/properties/pending.site-ports.json`으로 교체한다. 성공 시 저장 경로를 출력한다. 검증이나 저장이 실패하면 종료 코드 `1`을 반환하고 이전 대기 프로필을 보존한다. 재시도에서 새 프로필 저장에 성공한 뒤에 업데이트를 계속한다.

파일을 쓰지 않고 결과만 확인하려면 `./update/update-wall.sh capture`를 실행한다. 출력 JSON에는 포트, 내부 대상 주소, 출처 파일과 라벨이 포함된다. 운영 프로필은 Git 및 제품 번들과 별도로 관리한다.

- CCVM 서비스는 `systemctl show`로 활성 서비스와 실행 인수를 찾고, 실제 설정과 `ss`의 동일 PID 리스너를 대조한다.
- Cube와 SCVM은 `/etc/cluster.json`의 `ablecube`와 `scvmMngt`로 식별한다. 기존 YAML의 제품 job을 Prometheus 활성 대상과 대조한다. Cube Cockpit과 Mold는 Blackbox TCP의 성공 결과까지 확인한다. HCI의 Glue 포트는 기존 Grafana 데이터소스를 읽고 Glue의 `/-/ready` 응답을 확인한다.
- 서비스가 수집되지 않거나 포트·호스트·라벨이 불일치하면 종료 코드 `1`을 반환한다. 설치된 구성 함수는 제품 서비스당 포트 하나를 사용하므로, 같은 서비스에서 호스트별 포트가 다르면 해당 프로필의 생성을 중단한다.

## 번들 적용

기존 대상 CCVM의 작업 시간에 관리자 권한으로 실행한다. 백업 상위 경로는 기존 Wall·Netdive 설치 디렉터리와 수집 데이터 마운트 밖에 있는 사이트 전용 디렉터리를 사용한다.

```sh
./update/update-wall.sh apply /path/to/wall-reconfigure-bundle
```

대상 릴리즈는 `/usr/share/cloudstack-management/webapp/config.json`의 `buildVersion`에 있는 `Diplo` 또는 `Europa`를 사용한다. 해당 파일이 없거나 `V4.0-4.0.15`처럼 릴리즈명이 없는 구형 값은 `/etc/os-release`와 기존 Wall의 `properties/wall-release`에서 판별한다.

감지할 수 있는 릴리즈가 없으면 적용을 중단하고 `--release diplo`와 `--release europa` 재실행 예시를 출력한다. 확인한 릴리즈를 지정해 공통 번들을 적용하면 이후 Cockpit 재구성에서도 같은 값을 읽을 수 있도록 `properties/wall-release`를 추가한다. 기존 값과 충돌하거나 대상 릴리즈를 번들이 지원하지 않으면 서비스 정지 전에 중단한다.

템플릿 원본 `site_ports.py`를 포함한 공통 번들은 해당 스크립트도 같은 릴리즈를 판별하는지 확인한 뒤 적용한다. 스크립트가 대상에서 릴리즈를 판별하지 못하면 호환되는 템플릿 원본으로 번들을 다시 만들어야 한다.

기본 백업 경로는 `/var/backups/ablestack-wall`이다. 다른 경로가 필요하면 기존 디렉터리를 `--backup-dir`로 지정한다.

`apply`는 번들을 검증하고 포트 사전 점검을 실행한 뒤 기존 파일과 프로필을 백업한다. 이후 대상 CCVM에서 활성 상태인 Wall 유닛(Grafana·Prometheus·Loki·Promtail·Exporter·Netdive Analyzer)을 정지하고 Grafana DB의 SQLite 백업을 완료한 뒤 제품 파일을 교체한다. CCVM의 Mold나 데이터베이스 서비스, VM 전원, Cube 호스트는 `apply`의 서비스 제어 범위에 포함되지 않는다. 기존 `properties/`의 내용은 보존하면서 검증한 포트 프로필만 갱신한다.

- 승인된 실행 파일·제품 자산·Python·Grafana 플러그인과 `org`/`gfs` seed를 파일 단위로 교체하거나 추가한다. 기존 Prometheus·Loki·Netdive 설정과 서비스 유닛·환경값, Grafana INI, Promtail 역할별 설정은 현장 설정을 유지하도록 보존한다. 승인된 Prometheus Rule은 기존 동일 경로가 없는 경우 추가한다. provisioning과 wheel 설치는 보류한다.
- 운영 `grafana.db`, 인증서, Prometheus TSDB, Loki 로그, Promtail 위치 정보는 교체 대상에서 제외한다. 전체 디렉터리를 덮어쓰거나 기존 제품 파일을 삭제하는 작업은 수행하지 않는다.
- 파일 교체나 설치 후 `checkSitePorts`가 실패하면 파일과 프로필을 복구하고, `apply`에서 정지한 Wall 유닛을 다시 기동한다. 파일 복구에 실패하면 기동을 보류하고 백업 위치와 오류를 출력한다. Cockpit 재구성 이후 바뀐 운영 DB의 복원은 별도 절차다.
- 성공 후에는 기존 Cube Cockpit 모니터링 센터 구성으로 Wall을 재구성한다. 구성 후 백업의 `files.json`에 기록한 기존 활성 유닛과 실제 상태를 대조한다.

Grafana seed는 각 릴리즈의 승인된 원본을 사용한다. 번들에 `retain_template_auth`가 기록돼 있으면 적용 시 승인 해시를 다시 대조하고 템플릿의 기존 계정과 토큰을 그대로 사용한다. 필수 스키마, 무결성, 마이그레이션 이력과 필요한 플러그인 검사는 두 정책에 공통으로 적용한다. 최초 로그인 및 Mold·Infinity 인증 연동은 해당 템플릿의 격리 배포에서 검증한다.

## `config_wall.py` 입력 연결

템플릿에서 가져온 `config_wall.py`와 `site_ports.py`가 들어 있는 번들은 두 파일을 그대로 설치한다. [공통 구성 스크립트 패치](../update/config_wall-site-ports.patch)와 도구의 [포트 처리 코드](../update/site_ports.py)는 구형 번들 호환에 사용한다. 도구의 포트 처리 코드는 `capture`와 `prepare`에서도 사용한다. 기존 `config` 호출은 인자를 추가하지 않아도 고정 경로의 포트 프로필을 읽는다. 설치된 프로필의 URL로 데이터소스와 플러그인 설정을 갱신하고, Netdive 링크와 경보 안내문의 Mold 링크에 사이트 포트와 프로토콜을 반영한다.

## Cube Cockpit 모니터링 센터 구성

1. `update-wall.sh apply`의 성공과 사이트 업데이트 백업 위치를 확인한다. 별도로 스테이징하는 경우에는 `prepare`로 프로필을 생성하고 `properties/`와 프로필을 보존한다. 번들은 `*.site-ports.json`을 수록하지 않는다.
2. `apply`는 파일 배치 후 기존 모니터링 센터 구성에서 사용할 `--ccvm`, `--cube`, `--scvm` 인자로 CCVM의 `config_wall.py checkSitePorts`를 실행한다. 별도로 스테이징한다면 기존 Cockpit을 열기 전에 같은 검증을 실행해 `ready`를 확인한다.
3. 기존 Cube Cockpit 화면에서 모니터링 센터 구성을 실행한다. CCVM의 `config_wall.py`는 프로필을 읽어 Prometheus 대상과 제품 Grafana DB를 갱신한다. 기존 Grafana 리스너 설정과 TSDB·Loki 저장 경로를 유지하고, 프로필을 사용한 재구성에서는 기존 로그 수집 설정으로 Loki·Promtail을 재시작한다. 검증에 실패하면 DB 초기화 전에 중단한다.
4. 재구성 후에도 프로필을 같은 경로에 보존한다. 동일 사이트에서 모니터링 센터 구성을 다시 실행하면 기존 seed로 제품 DB를 다시 초기화하고 같은 포트 변환을 적용한다. `initDB()`의 전체 DB 초기화 동작은 유지되므로, 이전 실행 후 추가한 사용자 대시보드·경보는 새 제품 DB로 이관되지 않는다.

`capture`와 `checkSitePorts`는 상태 조회와 입력 검증만 수행한다. 실제 `config_wall.py config`에는 Grafana DB 초기화와 서비스 변경이 포함된다. Glue cron은 같은 포트 프로필을 사용하고 현재 Glue URL의 프로토콜과 경로를 유지한다. 최신 Diplo·Europa 템플릿의 실제 적용, 사용자 로그인, 원격 Cube·SCVM 수집과 서비스 재기동은 미검증이다.
