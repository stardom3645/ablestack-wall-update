# ABLESTACK Wall Update

ABLESTACK Wall packaging and update tools.

Wall 공통 번들은 Europa CCVM 템플릿의 실파일과 승인된 `org`·`gfs` 제품 DB 한 쌍으로 생성합니다. 대상 Diplo·Europa CCVM의 설정·포트·프로토콜·데이터 경로는 보존합니다.

템플릿의 `python/config_wall.py`와 `python/site_ports.py`를 승인 계획에 포함하면 두 파일을 원본 그대로 패키징하고 설치합니다. 이전 번들은 기존 스테이징 패치와 호환됩니다.

- [docs/](docs/)에는 [설계 문서](docs/DIPLO_WALL_UPDATE_DESIGN.md)와 문서가 참조하는 포트 조사 자료가 있습니다.
- [packaging/](packaging/)에는 [패키징 도구](packaging/package-wall.sh)가 있습니다. [CCVM 패키징 안내](docs/PACKAGING.md)와 [제품 기본값·Grafana 기본 콘텐츠](docs/PRODUCT-DEFAULTS.md)를 참고합니다.
- [update/](update/)의 `update-wall.sh apply`는 번들 검증, 사이트 포트 사전 점검, 백업, CCVM 제품 파일 교체를 수행합니다. `prepare`는 파일 교체 없이 포트 프로필만 저장합니다. [대상 CCVM 적용과 Cockpit 재구성](docs/SITE-PORT-PREFLIGHT.md)

## Europa 템플릿에서 공통 번들 만들기

Europa 템플릿에서 GitHub의 최신 도구를 한 번 내려받습니다. Python 3.9 이상, PyYAML, OpenSSL이 필요합니다.

```bash
curl -fL https://github.com/stardom3645/ablestack-wall-update/archive/refs/heads/main.tar.gz -o wall-tools.tar.gz &&
  tar -xzf wall-tools.tar.gz &&
  cd ablestack-wall-update-main
```

사내에서 승인한 DB와 설정을 기본 입력 경로인 `/var/tmp/wall-inputs`에 준비합니다. 제품 DB와 TLS 파일은 사내 보관본을 사용합니다.

```text
/var/tmp/wall-inputs/
├── common/
│   ├── grafana_org.db
│   └── grafana_gfs.db
├── serving/
│   ├── wall.crt
│   └── wall.key
└── reconfigure-plan.json
```

`reconfigure-plan.json`에는 템플릿 파일과 제품 DB의 승인 SHA-256을 기록합니다. `serving/`은 별도로 승인한 서버 인증서·키를 사용할 때 필요합니다. [승인 계획 작성](docs/PACKAGING.md)

인자 없이 실행하면 사전 점검, 패키징, 체크섬 검증을 한 번에 실행합니다. 검증을 통과한 결과는 `/var/tmp` 아래에 생성하고 경로를 출력합니다.

```bash
./packaging/build-common-wall.sh
```

다른 경로를 사용할 때만 `./packaging/build-common-wall.sh INPUT_DIR OUTPUT_DIR`로 지정합니다. 출력 경로만 기본값을 쓸 경우 두 번째 인자는 생략할 수 있습니다.

출력된 번들 디렉터리 전체를 접근이 제한된 사내 저장소로 복사합니다. 아래 번들 경로와 저장소 주소는 실제 값으로 바꿉니다.

```bash
scp -pr /var/tmp/europa-wall-YYYYMMDDTHHMMSSZ-ID release-user@artifacts.example.internal:/srv/releases/wall/
ssh release-user@artifacts.example.internal 'cd /srv/releases/wall/europa-wall-YYYYMMDDTHHMMSSZ-ID && sha256sum -c SHA256SUMS'
```

사이트에 적용할 때는 [적용 및 Cockpit 재구성 안내](docs/SITE-PORT-PREFLIGHT.md)를 따릅니다.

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
