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

도구 갱신부터 패키징까지 한 번에 하려면 아래 명령을 실행합니다. 템플릿에 Git을 설치할 필요 없이 `wget`과 `tar`를 사용합니다. `tools/wall-package`의 `packaging/`과 `update/`만 갱신하고 기존 승인 목록을 사용합니다.

```bash
(
  set -e
  cd /usr/share/ablestack/ablestack-wall
  archive=$(mktemp)
  trap 'rm -f -- "$archive"' EXIT
  wget -O "$archive" https://github.com/stardom3645/ablestack-wall-update/archive/refs/heads/main.tar.gz
  tar --no-same-owner --strip-components=1 --wildcards -xzf "$archive" \
    -C ./tools/wall-package '*/packaging/*' '*/update/*'
  ./tools/wall-package/packaging/build-common-wall.sh
)
```

스크립트는 `grafana/data/`에서 제품 DB를, `grafana/tls/`에서 인증서와 서버 키를 직접 읽습니다. `./tools/wall-package`에는 도구와 승인 목록만 둡니다. 검증한 번들은 `/var/tmp` 아래에 생성합니다. [템플릿 표준 경로](docs/PACKAGING.md#공통-번들-템플릿-표준-경로)

출력된 번들 디렉터리 전체를 접근이 제한된 사내 저장소로 복사합니다. 아래 번들 경로와 저장소 주소는 실제 값으로 바꿉니다.

```bash
scp -pr /var/tmp/europa-wall-YYYYMMDDTHHMMSSZ-ID release-user@artifacts.example.internal:/srv/releases/wall/
ssh release-user@artifacts.example.internal 'cd /srv/releases/wall/europa-wall-YYYYMMDDTHHMMSSZ-ID && sha256sum -c SHA256SUMS'
```

사내 저장소에서 `sha256sum -c SHA256SUMS`가 모두 성공하면 Europa 템플릿의 `/var/tmp/europa-wall-…/` 결과 폴더만 삭제합니다. 다음 빌드에는 `tools/wall-package/`의 도구와 승인 목록을 그대로 사용합니다.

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
