# ABLESTACK Wall Update

Europa CCVM 템플릿에서 만든 공통 번들을 Diplo·Europa CCVM에 적용합니다.

## 1. Europa 템플릿에서 도구 받기

`refresh-and-build.sh`가 없는 경우에만 실행하세요. 템플릿에 Git을 설치할 필요는 없습니다.

```bash
cd /usr/share/ablestack/ablestack-wall &&
  mkdir -p ./tools/wall-package/packaging &&
  wget -nv -O ./tools/wall-package/packaging/refresh-and-build.sh \
    https://raw.githubusercontent.com/stardom3645/ablestack-wall-update/main/packaging/refresh-and-build.sh &&
  chmod 0755 ./tools/wall-package/packaging/refresh-and-build.sh
```

## 2. 공통 번들 만들기

```bash
cd /usr/share/ablestack/ablestack-wall &&
  ./tools/wall-package/packaging/refresh-and-build.sh
```

이 명령은 GitHub에서 최신 도구를 받아 패키징과 검증까지 실행합니다. 기존 `grafana/data/` 제품 DB, `grafana/tls/` 인증서, `tools/wall-package/reconfigure-plan.json` 승인 목록을 사용합니다. [패키징 준비 사항](docs/PACKAGING.md#공통-번들-템플릿-표준-경로)

완료하면 `/var/tmp/wall-update-날짜-해시.tar` 파일 하나와 복사·압축 풀기·적용 명령이 표시됩니다. 파일에는 Wall 파일, 체크섬, 적용 도구가 함께 들어 있습니다.

## 3. 대상 CCVM에 옮기고 적용하기

Wall 업데이트는 Cube Cockpit에서 모니터링 센터 구성을 마쳤고 Wall 서비스가 실행 중인 CCVM에 적용하세요. 미구성 CCVM은 먼저 모니터링 센터를 구성해야 합니다.

1. **템플릿에서** 출력된 `scp` 명령의 `TARGET_CCVM`을 업데이트할 CCVM 주소로 바꿔 `.tar` 파일을 복사하세요.
2. **대상 CCVM에서 압축 풀기**. root로 접속해 출력된 `tar` 명령을 처음 한 번만 실행하세요. 이미 압축을 풀었다면 3번부터 진행하세요.
3. **대상 CCVM에서 적용**. 압축을 푼 폴더에서 `./update/update-wall.sh apply`를 실행하세요. 번들 경로를 생략하면 현재 폴더를 사용합니다. 적용 도구는 릴리즈와 기존 포트를 확인하고 `/var/backups/ablestack-wall`에 백업한 뒤 파일을 교체합니다. 적용이 끝나면 출력 마지막 줄에 이번 백업의 전체 경로가 표시됩니다.
   로컬 Image Renderer를 사용하는 HTTPS 사이트에서는 기존 서버 인증서를 유지하고, Renderer의 Chromium 계정에 필요한 인증서 신뢰를 등록할 수 있습니다. 대상 CCVM에 `certutil`이 있으면 자동 등록을 진행합니다. 없으면 안내를 표시하고 Wall 업데이트를 계속합니다.
   버전 정보를 찾을 수 없다는 메시지가 나오면 대상 릴리즈를 확인하고, 출력된 `--release diplo` 또는 `--release europa` 예시로 다시 실행하세요.
4. **브라우저에서** 적용 성공 후 Cube Cockpit을 열고 모니터링 센터 구성을 실행하세요. [적용 및 Cockpit 재구성 절차](docs/SITE-PORT-PREFLIGHT.md)

## 4. 번들 보관하기

번들을 보관하려면 `.tar` 파일을 접근이 제한된 사내 저장소에 복사하세요. 양쪽 파일의 `sha256sum` 값이 일치하면 템플릿의 전송 파일을 삭제해도 됩니다.

## 기본 포트와 초기 로그인

표는 Diplo·Europa 템플릿 기준입니다. 기존 사이트에 적용할 때는 사전 점검으로 읽은 사이트의 포트와 프로토콜을 유지합니다.

| 서비스 | Diplo | Europa |
| --- | ---: | ---: |
| Wall HTTPS | 8081 | 18081 |
| Prometheus | 3001 | 13001 |
| Libvirt Exporter | 3002 | 13002 |
| Node Exporter | 3003 | 13003 |
| Process Exporter | 3004 | 13004 |
| Blackbox Exporter | 3005 | 13005 |
| IPMI Exporter | 3006 | 13006 |
| License Exporter | 3007 | 13007 |
| Loki | 3100 | 13100 |
| Netdive Analyzer | 8082 | 18082 |
| Cube Cockpit | 9090 | 19090 |
| Mold 웹 수집 대상 | 8080 | 18443 |
| Mold DB | 3306 | 13306 |
| Glue Prometheus | 9095 | 9095 |

| 최초 구성 시 Wall 관리자 | Diplo | Europa |
| --- | --- | --- |
| 로그인 ID | `admin` | `ablestack` |
| 공용 제품 DB 초기 비밀번호 | `password` | `password` |

위 비밀번호는 공용 제품 DB를 처음 구성할 때 사용하는 초기값입니다. 최초 로그인 후 변경합니다. 이미 비밀번호를 변경한 사이트에서 API 키를 새로 발급할 때는 해당 실행 환경의 `WALL_GRAFANA_ADMIN_PASSWORD`로 현재 비밀번호를 전달합니다. 운영 비밀번호, 발급 토큰과 완성 번들은 사내에서 관리합니다.

## 부록 · 업데이트가 변경하는 파일

### 1. 제품 파일

상대 경로는 `/usr/share/ablestack/ablestack-wall/` 기준입니다. 번들에 승인된 파일만 적용합니다. 사이트별 적용 대상은 백업 폴더의 `files.json`에서 `install` 항목으로 확인할 수 있습니다.

| 구성 요소 | 파일·경로 | 적용 동작 |
| --- | --- | --- |
| Wall · 실행 파일과 화면 | `grafana/bin/`, `grafana/public/` | 교체·추가 |
| Wall · 제품 플러그인 | `grafana/data/plugins/` | 교체·추가 |
| Wall · 제품 DB | `grafana/data/grafana_org.db`, `grafana/data/grafana_gfs.db` | 교체·추가 |
| Wall · 인증 파일 | `grafana/tls/` | 누락 시 추가 |
| Prometheus · 실행 파일 | `prometheus/prometheus`, `prometheus/promtool` | 교체·추가 |
| Prometheus · 규칙 | `prometheus/`의 승인된 규칙 YAML | 누락 시 추가 |
| Loki | `loki/loki` | 교체·추가 |
| Promtail · 실행 파일 | `promtail/promtail` | 교체·추가 |
| Promtail · 역할별 설정 | `promtail/promtail-*-config.yaml` | 누락 시 추가 |
| Node Exporter | `node-exporter/node_exporter` | 교체·추가 |
| Process Exporter | `process-exporter/process-exporter` | 교체·추가 |
| Blackbox Exporter | `blackbox-exporter/blackbox_exporter` | 교체·추가 |
| Netdive · Analyzer 실행 파일 | `/usr/share/ablestack/ablestack-netdive/ablestack-netdive` | 교체·추가 |
| Netdive · 구성 스크립트 | `python/config_netdive.py` | 교체·추가 |
| Wall 구성 스크립트 | `python/config_wall.py`, `python/site_ports.py` 등 | 교체·추가 |

### 2. 사이트 설정과 재구성

| 단계 | 파일·항목 | 처리 방식 |
| --- | --- | --- |
| 패키지 적용 | `properties/pending.site-ports.json` | 사전 점검에서 읽은 사이트 포트와 프로토콜을 기록 |
| 패키지 적용 | `properties/wall-release` | 릴리즈 자동 감지가 안 돼 `--release`로 지정한 경우 추가 |
| 패키지 적용 | `/etc/systemd/system/netdive-analyzer.service`, `/usr/share/ablestack/ablestack-netdive/netdive.yml` | 번들에 수록하며 사이트의 기존 파일 보존 |
| 구형 Diplo 호환 | `netdive.yml`의 `mold.db.passwordFile` | 기존 인증 정보를 재사용할 수 있을 때만 파일 참조 추가 |
| 패키지 적용 | 기존 서비스 설정·인증서, 운영 `grafana.db`, Prometheus·Loki 수집 데이터 | 보존 |
| Cockpit 재구성 | Prometheus 수집 설정 | 기존 사이트 포트·프로토콜 반영 |
| Cockpit 재구성 | 운영 `grafana/data/grafana.db` | 제품 DB로 초기화한 뒤 쿼리·데이터소스·링크에 사이트 설정 반영 |
| Cockpit 재구성 | Netdive 서비스 | CCVM Analyzer와 Cube의 기존 Agent 서비스 재시작 |

운영 DB에만 있던 사용자 대시보드와 경보는 재구성 시 새 DB로 이관되지 않습니다. [상세 적용·재구성 절차](docs/SITE-PORT-PREFLIGHT.md)

### 3. Diplo와 Europa 차이

두 릴리즈는 같은 패키지를 사용합니다. Cockpit 재구성 시 초기 관리자 ID는 Diplo가 `admin`, Europa가 `ablestack`입니다.
