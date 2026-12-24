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

완료하면 `/var/tmp/europa-wall-….tar` 파일 하나와 복사·적용 명령이 표시됩니다. 파일에는 Wall 파일, 체크섬, 적용 도구가 함께 들어 있습니다.

## 3. 대상 CCVM에 옮기고 적용하기

1. **템플릿에서** 출력된 `scp` 명령의 `TARGET_CCVM`을 업데이트할 CCVM 주소로 바꿔 `.tar` 파일을 복사하세요.
2. **대상 CCVM에서** root로 접속해 출력된 명령으로 파일을 풀고 `./update/update-wall.sh apply .`를 실행하세요. 폴더는 파일을 풀 때 생성됩니다. 적용 도구는 릴리즈와 기존 포트를 확인하고 `/var/backups/ablestack-wall`에 백업한 뒤 파일을 교체합니다.
   버전 정보를 찾을 수 없다는 메시지가 나오면 대상 릴리즈를 확인하고, 출력된 `--release diplo` 또는 `--release europa` 예시로 다시 실행하세요.
3. **브라우저에서** 적용 성공 후 Cube Cockpit을 열고 모니터링 센터 구성을 실행하세요. [적용 및 Cockpit 재구성 절차](docs/SITE-PORT-PREFLIGHT.md)

## 4. 번들 보관하기

번들을 보관하려면 `.tar` 파일을 접근이 제한된 사내 저장소에 복사하세요. 양쪽 파일의 `sha256sum` 값이 일치하면 템플릿의 전송 파일을 삭제해도 됩니다.

## 기본 포트와 초기 로그인

표는 Diplo·Europa 템플릿 기준입니다. 기존 사이트에 적용할 때는 사전 점검으로 읽은 사이트의 포트와 프로토콜을 유지합니다.

| 서비스 | Diplo | Europa |
| --- | ---: | ---: |
| Wall Grafana HTTPS | 8081 | 18081 |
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

아래 상대 경로는 `/usr/share/ablestack/ablestack-wall/` 기준입니다. 번들에 승인된 파일만 적용하며, 사이트별 적용 대상 경로는 백업 폴더의 `files.json`에서 `install` 항목으로 확인할 수 있습니다.

| 적용 방식 | 대상 |
| --- | --- |
| 교체·추가 | `grafana/bin/`, `grafana/public/`, 제품 플러그인, `grafana/data/grafana_org.db`·`grafana_gfs.db`, `python/config_wall.py`·`python/site_ports.py` 등 승인된 Python 스크립트 |
| 교체·추가 | `prometheus/prometheus`, `prometheus/promtool`, `loki/loki`, `promtail/promtail`, Node·Process·Blackbox Exporter 실행 파일, `/usr/share/ablestack/ablestack-netdive/ablestack-netdive` |
| 누락 시 추가 | 승인된 Prometheus 규칙, Promtail 역할별 설정, `grafana/tls/`의 인증 파일 |
| 사이트별 갱신 | `properties/pending.site-ports.json`. 버전 정보가 없어 `--release`로 지정한 경우 `properties/wall-release`도 추가 |

`apply` 단계에서는 기존 서비스 설정, 인증서, 운영 `grafana.db`, Prometheus·Loki 수집 데이터를 보존합니다. 이후 **Cockpit 재구성**은 제품 DB로 운영 `grafana.db`를 초기화하고, 저장한 사이트 포트·프로토콜을 Prometheus 수집 설정과 Grafana 쿼리·데이터소스·링크에 반영합니다. 운영 DB에만 있던 사용자 대시보드와 경보는 새 DB로 이관되지 않습니다. [상세 적용·재구성 절차](docs/SITE-PORT-PREFLIGHT.md)

**Diplo·Europa 차이**는 재구성 시 적용하는 초기 관리자 ID입니다. Diplo는 `admin`, Europa는 `ablestack`을 사용합니다. 두 릴리즈 모두 같은 패키지를 사용하고 각 사이트의 기존 포트와 프로토콜을 유지합니다.
