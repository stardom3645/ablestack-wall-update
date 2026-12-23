# ABLESTACK Wall Update

ABLESTACK Wall packaging and update tools.

Wall 공통 번들은 Europa CCVM 템플릿의 실파일과 승인된 `org`·`gfs` 제품 DB 한 쌍으로 생성합니다. 대상 Diplo·Europa CCVM의 설정·포트·프로토콜·데이터 경로는 보존합니다.

템플릿의 `python/config_wall.py`와 `python/site_ports.py`를 승인 계획에 포함하면 두 파일을 원본 그대로 패키징하고 설치합니다. 이전 번들은 기존 스테이징 패치와 호환됩니다.

- [docs/](docs/)에는 [설계 문서](docs/DIPLO_WALL_UPDATE_DESIGN.md)와 문서가 참조하는 포트 조사 자료가 있습니다.
- [packaging/](packaging/)에는 [패키징 도구](packaging/package-wall.sh)가 있습니다. [CCVM 패키징 안내](docs/PACKAGING.md)와 [제품 기본값·Grafana 기본 콘텐츠](docs/PRODUCT-DEFAULTS.md)를 참고합니다.
- [update/](update/)의 `update-wall.sh apply`는 번들 검증, 사이트 포트 사전 점검, 백업, CCVM 제품 파일 교체를 수행합니다. `prepare`는 파일 교체 없이 포트 프로필만 저장합니다. [대상 CCVM 적용과 Cockpit 재구성](docs/SITE-PORT-PREFLIGHT.md)

## Europa 템플릿에서 공통 번들 만들기

Europa 템플릿에서 Wall 설치 디렉터리로 이동해 실행합니다. Python 3.9 이상, PyYAML, OpenSSL이 필요합니다.

```bash
cd /usr/share/ablestack/ablestack-wall
./tools/wall-package/packaging/build-common-wall.sh
```

도구 갱신과 패키징을 한 번에 하려면 Wall 설치 디렉터리에서 다음을 실행합니다.

```bash
./tools/wall-package/packaging/refresh-and-build.sh
```

실행할 때마다 다음 순서로 진행합니다.

1. GitHub `main`의 최신 도구를 `wget`으로 내려받아 임시 폴더에 풉니다. 템플릿에 Git을 설치할 필요가 없습니다.
2. `tools/wall-package/packaging/`과 `tools/wall-package/update/`에서 같은 경로의 도구 파일은 교체하고 새 파일은 추가합니다. 기존 승인 목록과 템플릿의 제품 DB·인증서를 그대로 사용합니다.
3. 갱신한 도구로 사전 점검, 번들 생성, 체크섬 검증을 실행합니다. 성공하면 `/var/tmp/europa-wall-…/` 아래의 새 번들 경로와 테스트 CCVM에 복사하고 적용할 명령을 출력합니다.

이 스크립트가 없는 템플릿이라면 처음에만 아래 명령을 실행해 내려받습니다.

```bash
wget -nv -O ./tools/wall-package/packaging/refresh-and-build.sh https://raw.githubusercontent.com/stardom3645/ablestack-wall-update/main/packaging/refresh-and-build.sh &&
  chmod 0755 ./tools/wall-package/packaging/refresh-and-build.sh
```

스크립트는 `grafana/data/`에서 제품 DB를, `grafana/tls/`에서 인증서와 서버 키를 직접 읽습니다. `./tools/wall-package`에는 도구와 승인 목록만 둡니다. 검증한 번들은 `/var/tmp` 아래에 생성합니다. [템플릿 표준 경로](docs/PACKAGING.md#공통-번들-템플릿-표준-경로)

### 테스트 CCVM에 적용

1. 완료 메시지의 `TEST_CCVM`을 대상 주소로 바꿔 템플릿에서 복사 명령을 실행합니다. 번들 디렉터리와 적용에 필요한 `packaging/`, `update/` 도구를 함께 복사합니다.
2. 대상 CCVM에 root로 접속해 출력된 `apply` 명령을 실행합니다. Europa는 `--release europa`, Diplo는 `--release diplo`를 지정합니다. 적용 과정에서 기존 사이트 포트를 확인하고 `/var/backups/ablestack-wall`에 백업한 뒤 파일을 교체합니다.
3. 적용이 성공하면 Cube Cockpit에서 모니터링 센터를 구성합니다. [적용 및 Cockpit 재구성 안내](docs/SITE-PORT-PREFLIGHT.md)

### 사내 저장소에 보관

보관할 때는 출력된 번들 디렉터리 전체를 접근이 제한된 사내 저장소로 복사합니다. 아래 번들 경로와 저장소 주소는 실제 값으로 바꿉니다.

```bash
scp -pr /var/tmp/europa-wall-YYYYMMDDTHHMMSSZ-ID release-user@artifacts.example.internal:/srv/releases/wall/
ssh release-user@artifacts.example.internal 'cd /srv/releases/wall/europa-wall-YYYYMMDDTHHMMSSZ-ID && sha256sum -c SHA256SUMS'
```

사내 저장소에서 `sha256sum -c SHA256SUMS`가 모두 성공하면 Europa 템플릿의 `/var/tmp/europa-wall-…/` 결과 폴더만 삭제합니다. 다음 빌드에는 `tools/wall-package/`의 도구와 승인 목록을 그대로 사용합니다.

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
