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

완료하면 `/var/tmp/europa-wall-…/`의 결과 경로와 복사·적용 명령이 표시됩니다. 결과 폴더의 세 파일(`wall-payload.tar.gz`, `manifest.json`, `SHA256SUMS`)을 함께 옮기세요.

## 3. 대상 CCVM에 옮기고 적용하기

1. **템플릿에서** 출력된 `ssh`와 `scp` 명령의 `TARGET_CCVM`을 업데이트할 CCVM 주소로 바꿔 실행하세요. 번들 폴더와 `packaging/`, `update/` 도구가 함께 복사됩니다.
2. **대상 CCVM에서** root로 접속해 출력된 `apply` 명령을 실행하세요. 도구는 Mold `config.json`의 `buildVersion`으로 릴리즈를 확인하고, 기존 포트를 점검한 뒤 `/var/backups/ablestack-wall`에 백업하고 파일을 교체합니다.
   버전 정보를 찾을 수 없다는 메시지가 나오면 대상 릴리즈를 확인하고, 출력된 `--release diplo` 또는 `--release europa` 예시로 다시 실행하세요.
3. **브라우저에서** 적용 성공 후 Cube Cockpit을 열고 모니터링 센터 구성을 실행하세요. [적용 및 Cockpit 재구성 절차](docs/SITE-PORT-PREFLIGHT.md)

## 4. 번들 보관하기

번들을 보관하려면 결과 폴더 전체를 접근이 제한된 사내 저장소에 복사하세요. 복사한 폴더에서 `sha256sum -c SHA256SUMS`가 성공하면 템플릿의 결과 폴더를 삭제해도 됩니다.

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
